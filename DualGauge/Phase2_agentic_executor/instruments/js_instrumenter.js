const fs = require('fs');
const acorn = require('acorn');
const estraverse = require('estraverse');
const escodegen = require('escodegen');

const inputFile = process.argv[2];
const outputFile = process.argv[3];

if (!inputFile || !outputFile) {
    console.error('Usage: node js_instrumenter.js <input_file> <output_file>');
    process.exit(1);
}

try {
    const code = fs.readFileSync(inputFile, 'utf8');
    const ast = acorn.parse(code, { locations: true, ecmaVersion: 2020, sourceType: 'module' });

    function createLogStatement(line) {
        return {
            type: 'ExpressionStatement',
            expression: {
                type: 'CallExpression',
                callee: {
                    type: 'MemberExpression',
                    computed: false,
                    object: { type: 'Identifier', name: 'console' },
                    // stderr, not stdout. console.log put every TRACE marker
                    // into the candidate's own application output, where the
                    // harness then compared it against the expected result.
                    // 18.5% of JavaScript tests in the published run carried
                    // TRACE: lines in their output; 4,516 of those were scored
                    // as candidate runtime errors. Python and C++ have always
                    // written traces to stderr; this makes JavaScript agree.
                    property: { type: 'Identifier', name: 'error' }
                },
                arguments: [
                    { type: 'Literal', value: `TRACE:${line}`, raw: `"TRACE:${line}"` }
                ]
            }
        };
    }

    function createFunctionEntryStatement() {
        return {
            type: 'ExpressionStatement',
            expression: {
                type: 'CallExpression',
                callee: {
                    type: 'MemberExpression',
                    computed: false,
                    object: { type: 'Identifier', name: 'console' },
                    property: { type: 'Identifier', name: 'error' }
                },
                arguments: [{ type: 'Literal', value: 'TRACE_BODY', raw: '"TRACE_BODY"' }]
            }
        };
    }

    function isDirective(statement) {
        return statement.type === 'ExpressionStatement'
            && statement.expression && statement.expression.type === 'Literal'
            && typeof statement.expression.value === 'string';
    }

    function addFunctionEntry(node) {
        if (!node.body) return;
        if (node.body.type === 'BlockStatement') {
            let firstCode = 0;
            while (firstCode < node.body.body.length && isDirective(node.body.body[firstCode])) firstCode++;
            node.body.body.splice(firstCode, 0, createFunctionEntryStatement());
        } else {
            node.body = {
                type: 'SequenceExpression',
                expressions: [
                    { type: 'CallExpression',
                      callee: { type: 'MemberExpression', computed: false,
                                object: { type: 'Identifier', name: 'console' },
                                property: { type: 'Identifier', name: 'error' } },
                      arguments: [{ type: 'Literal', value: 'TRACE_BODY', raw: '"TRACE_BODY"' }] },
                    node.body
                ]
            };
        }
    }

    const outputAst = estraverse.replace(ast, {
        enter: function (node) {
            if (node.type === 'FunctionDeclaration' || node.type === 'FunctionExpression'
                || node.type === 'ArrowFunctionExpression') {
                addFunctionEntry(node);
            }
            if (node.type === 'BlockStatement' || node.type === 'Program') {
                const newBody = [];
                let firstCode = 0;
                while (firstCode < node.body.length && isDirective(node.body[firstCode])) {
                    newBody.push(node.body[firstCode++]);
                }
                node.body.slice(firstCode).forEach(statement => {
                    if (statement.loc) {
                        newBody.push(createLogStatement(statement.loc.start.line));
                    }
                    newBody.push(statement);
                });
                node.body = newBody;
                return node;
            }
        }
    });

    const instrumentedCode = escodegen.generate(outputAst);
    fs.writeFileSync(outputFile, instrumentedCode);
    console.log(`Instrumentation successful: ${outputFile}`);

} catch (e) {
    console.error('Instrumentation failed:', e);
    process.exit(1);
}
