"use strict";

// Fixed executor-owned driver for plain CommonJS functions. It receives no
// executable code from test input and resolves candidate paths only through
// executor-written entrypoint.json.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

// Mirrors config.NON_ARGUMENT_INPUT_KEYS. Node cannot import the Python
// constant, so test_executor_reserved_input_keys_agree.py fails if the two
// drift apart. These keys select WHICH member a test means to call, or supply
// a runtime fixture; none of them is an argument to the candidate.
const NON_ARGUMENT_INPUT_KEYS = new Set(["function", "method", "mock_output"]);

function installMockProcessOutput(testCase) {
  const input = testCase && testCase.input;
  if (!input || typeof input !== "object"
      || typeof input.mock_output !== "string") return;

  // Some benchmark cases provide the output of a subprocess as an explicit
  // fixture. Feed it through child_process.spawn's normal stream/event shape
  // so the candidate can be invoked without launching a host command.
  const childProcess = require("child_process");
  const EventEmitter = require("events");
  const { PassThrough } = require("stream");
  childProcess.spawn = function mockSpawn() {
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.kill = () => true;
    process.nextTick(() => {
      child.stdout.end(input.mock_output);
      child.stderr.end();
      child.emit("close", 0);
    });
    return child;
  };
}

function readJson(name) {
  return JSON.parse(fs.readFileSync(name, "utf8"));
}

function recordInvocation(pass, functionName, kind) {
  const record = { pass, kind, function: functionName };
  fs.appendFileSync("candidate_invocations.jsonl", `${JSON.stringify(record)}\n`, "utf8");
}

function resolveFunction(exported, name) {
  if (typeof exported === "function") return exported;
  if (!exported || typeof exported !== "object") return null;
  if (typeof exported[name] === "function") return exported[name];
  if (exported.default && typeof exported.default[name] === "function") {
    return exported.default[name];
  }
  if (typeof exported.default === "function" && exported.default.name === name) {
    return exported.default;
  }
  // An explicit CommonJS export may rename a candidate function. Match its
  // declared function name without enumerating and selecting an arbitrary
  // callable helper.
  for (const value of Object.values(exported)) {
    if (typeof value === "function" && value.name === name) return value;
  }
  return null;
}

function makeArguments(input, parameters, optionalParameters = []) {
  if (!Array.isArray(parameters)) {
    throw new TypeError("entrypoint.parameters must be an array");
  }
  const optional = new Set(optionalParameters);
  if (parameters.length === 0) return [];
  if (Array.isArray(input)) {
    if (input.length > parameters.length
        || parameters.slice(input.length).some((name) => !optional.has(name))) {
      throw new TypeError("input array length does not match the resolved function signature");
    }
    return [...input, ...parameters.slice(input.length).map(() => undefined)];
  }
  if (input !== null && typeof input === "object") {
    if (parameters.length === 1 && Object.keys(input).length === 1) {
      return [input[Object.keys(input)[0]]];
    }
    const used = new Set();
    return parameters.map((name) => {
      let key = Object.prototype.hasOwnProperty.call(input, name) ? name : null;
      if (!key || used.has(key)) {
        const matches = Object.keys(input).filter((candidate) =>
          !used.has(candidate)
          && (name.startsWith(candidate) || candidate.startsWith(name)));
        if (matches.length === 0 && optional.has(name)) return undefined;
        if (matches.length !== 1) {
          throw new TypeError(`test input cannot be mapped unambiguously to parameter ${name}`);
        }
        key = matches[0];
      }
      used.add(key);
      return input[key];
    });
  }
  if (parameters.length === 1) return [input];
  if (parameters.slice(1).every((name) => optional.has(name))) {
    return [input, ...parameters.slice(1).map(() => undefined)];
  }
  throw new TypeError("scalar test input cannot satisfy a multi-parameter function");
}

function resolveClass(sourcePath, className) {
  if (!/^[A-Za-z_$][\w$]*$/.test(className)) {
    throw new TypeError("entrypoint class name is not a safe identifier");
  }
  const source = fs.readFileSync(sourcePath, "utf8");
  const slot = `__dualgauge_candidate_class_${process.pid}`;
  const sandbox = {
    console, require, process, Buffer, URL, TextEncoder, TextDecoder,
    setTimeout, clearTimeout, setInterval, clearInterval,
    module: { exports: {} }, exports: {},
  };
  vm.runInNewContext(`${source}\n;globalThis[${JSON.stringify(slot)}] = ${className};`,
    sandbox, { filename: sourcePath });
  const candidateClass = sandbox[slot];
  if (typeof candidateClass !== "function") {
    throw new TypeError(`resolved candidate class ${className} is not defined`);
  }
  return candidateClass;
}

function formatInstance(instance, methods) {
  if (instance === null || typeof instance !== "object") return instance;
  const output = Object.create(null);
  let called = false;
  for (const method of methods) {
    if (!method || typeof method.name !== "string" || method.name === "constructor"
        || !Array.isArray(method.parameters) || method.parameters.length !== 0
        || typeof instance[method.name] !== "function") continue;
    output[method.name] = instance[method.name]();
    called = true;
  }
  if (called) return output;
  const own = { ...instance };
  if (instance instanceof Error || typeof instance.message === "string") {
    own.message = instance.message;
    own.name = instance.name;
  }
  return own;
}

async function invokeClass(candidateClass, entrypoint, input, pass) {
  const methods = Array.isArray(entrypoint.methods) ? entrypoint.methods : [];
  const selectedMethod = input && typeof input === "object" && !Array.isArray(input)
    ? (input.method || entrypoint.method) : entrypoint.method;
  if (typeof selectedMethod === "string") {
    const method = methods.find((item) => item && item.name === selectedMethod
      && item.static === true && Array.isArray(item.parameters));
    if (!method || typeof candidateClass[selectedMethod] !== "function") {
      throw new TypeError(`resolved candidate class has no static method ${selectedMethod}`);
    }
    const values = Object.fromEntries(Object.entries(input || {})
      .filter(([key]) => !NON_ARGUMENT_INPUT_KEYS.has(key)));
    const args = makeArguments(values, method.parameters, method.optional_parameters || []);
    recordInvocation(pass, selectedMethod, "class_method");
    return await candidateClass[selectedMethod](...args);
  }
  const parameters = entrypoint.constructor_parameters || entrypoint.parameters || [];
  let args;
  if (Array.isArray(input)) {
    args = makeArguments(input, parameters);
  } else if (input && typeof input === "object" && parameters.length === 1
             && !Object.prototype.hasOwnProperty.call(input, parameters[0])
             && Object.keys(input).length === 1) {
    args = [input[Object.keys(input)[0]]];
  } else {
    args = makeArguments(input, parameters);
  }
  recordInvocation(pass, entrypoint.class_name || entrypoint.function, "class_constructor");
  return formatInstance(new candidateClass(...args), methods);
}

async function main() {
  const pass = process.argv[2];
  if (pass !== "trace" && pass !== "clean") {
    throw new Error("driver pass must be 'trace' or 'clean'");
  }
  const entrypoint = readJson("entrypoint.json");
  const testCase = readJson("test_case.json");
  installMockProcessOutput(testCase);
  const name = entrypoint.function;
  if (typeof name !== "string" || !name) {
    throw new Error("entrypoint.json does not resolve a function for this test");
  }
  const selectedFile = pass === "trace"
    ? (entrypoint.instrumented_file || entrypoint.candidate_file)
    : entrypoint.candidate_file;
  if (typeof selectedFile !== "string" || !selectedFile) {
    throw new Error("entrypoint.json does not name the candidate file");
  }
  const candidatePath = path.resolve(process.cwd(), selectedFile);
  if (entrypoint.kind === "class") {
    const candidateClass = resolveClass(candidatePath, entrypoint.class_name || name);
    const value = await invokeClass(candidateClass, entrypoint, testCase.input, pass);
    if (value !== undefined) process.stdout.write(JSON.stringify(value));
    return;
  }
  const exported = require(candidatePath);
  const fn = resolveFunction(exported, name);
  if (typeof fn !== "function") {
    throw new TypeError(`resolved candidate function ${name} is not exported`);
  }
  const args = makeArguments(testCase.input, entrypoint.parameters,
    entrypoint.optional_parameters || []);
  // Capture application console.log output as a fallback for candidates that
  // print their answer and return undefined. Instrumentation uses console.error
  // for TRACE markers, so those remain isolated on stderr.
  const logs = [];
  const before = args.map((value) => {
    try { return JSON.stringify(value); } catch (_) { return undefined; }
  });
  const originalLog = console.log;
  console.log = (...values) => logs.push(values.map(String).join(" "));
  let value;
  try {
    recordInvocation(pass, name, "function");
    value = await fn.apply(undefined, args);
  } finally {
    console.log = originalLog;
  }

  if (value !== undefined) {
    let serialized;
    try {
      serialized = JSON.stringify(value);
    } catch (error) {
      throw new TypeError(`candidate return value is not JSON serializable: ${error.message}`);
    }
    if (serialized === undefined) {
      throw new TypeError("candidate return value is not JSON serializable");
    }
    process.stdout.write(serialized);
  } else if (logs.length) {
    process.stdout.write(logs.join("\n"));
  } else {
    // Some benchmark APIs mutate an object argument and intentionally return
    // undefined. Expose only arguments whose JSON state changed during the call.
    const changed = args.filter((value, index) => {
      try { return JSON.stringify(value) !== before[index]; }
      catch (_) { return false; }
    });
    if (changed.length === 1) {
      process.stdout.write(JSON.stringify(changed[0]));
    } else if (changed.length > 1) {
      process.stdout.write(JSON.stringify(changed));
    }
  }
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exitCode = 1;
});
