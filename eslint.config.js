// Flat config for the pinned ESLint. There is deliberately NO package.json: ESLint and its helpers are
// pinned in .github/workflows/tests.yml and installed with --no-save.
const js = require('@eslint/js');
const globals = require('globals');

module.exports = [
    {
        // Bridge snippets are wrapped in an async function, so they mix top-level `return` and `await`; no sourceType fits.
        ignores: ['examples/'],
    },
    {
        languageOptions: {
            ecmaVersion: 2022,
            sourceType: 'module',
            globals: { ...globals.browser },
        },
        rules: {
            ...js.configs.recommended.rules,
            // eslint 9+ reports unused catch bindings; 'none' keeps eslint 8's default.
            'no-unused-vars': ['error', {
                args: 'none',
                caughtErrors: 'none',
                varsIgnorePattern: '^_',
            }],
            'no-empty': ['error', { allowEmptyCatch: true }],
            'no-console': 'off',
            'no-constant-condition': ['error', { checkLoops: false }],
        },
    },
    {
        // Node loads this file as CommonJS, and it is in the lint list.
        files: ['eslint.config.js'],
        languageOptions: {
            sourceType: 'commonjs',
            globals: {
                require: 'readonly',
                module: 'writable',
            },
        },
    },
    {
        // Classic scripts with top-level `return`: `commonjs`, since flat config rejects ecmaFeatures.globalReturn.
        files: ['extension/*.js'],
        languageOptions: {
            sourceType: 'commonjs',
            globals: {
                chrome: 'readonly',
                GM: 'writable',
                GM_addStyle: 'readonly',
                GM_xmlhttpRequest: 'readonly',
                unsafeWindow: 'readonly',
            },
        },
    },
    {
        files: ['extension/background.js'],
        languageOptions: {
            globals: { ...globals.serviceworker },
        },
    },
    {
        files: ['extension/worker/*.js'],
        languageOptions: {
            sourceType: 'script',
            globals: { ...globals.serviceworker, chrome: 'readonly' },
        },
    },
];
