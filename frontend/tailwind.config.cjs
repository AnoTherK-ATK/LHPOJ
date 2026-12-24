module.exports = {
    content: {
        relative: true,
        files: ['../templates/base_ink.html', '../templates/ink/**/*.html', './src/**/*.ts'],
    },
    corePlugins: { preflight: false },
    theme: {
        extend: {
            colors: { paper: 'var(--paper)', ink: 'var(--ink)', rule: 'var(--rule)' },
        },
    },
}
