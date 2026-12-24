/** Content globs MUST include modes.html and the TS sources — a class that only
 *  appears in JS is otherwise purged, which is the bug that shipped dead styles
 *  in six releases. */
const t = (name) => `rgb(var(--c-${name}) / <alpha-value>)`
const fam = (name) => ({
  DEFAULT: t(name), active: t(`${name}-active`), soft: t(`${name}-soft`),
  text: t(`${name}-text`), contrast: t(`${name}-contrast`),
})

export default {
  content: [
    './index.html',
    './src/**/*.{ts,js}',
    // The MatchView renderer styles itself (styles/match-ui.css), not with utilities; it was
    // outside this glob until it moved here, and scanning it would only mint
    // stray utilities from its prose ("ordinal").
    '!./src/matchview/**',
    '../static/modes.html',
  ],
  theme: {
    extend: {
      // Semantic tokens only — raw palette classes are banned by test_theme.py.
      // Values live in styles/theme.css, one block per [data-theme].
      colors: {
        app: t('app'),
        surface: { 1: t('surface-1'), 2: t('surface-2'), 3: t('surface-3') },
        line: t('line'),
        ink: { bright: t('ink-bright'), DEFAULT: t('ink'), muted: t('ink-muted'), faint: t('ink-faint') },
        accent: fam('accent'), ok: fam('ok'), info: fam('info'), warn: fam('warn'),
        danger: fam('danger'), tournament: fam('tournament'),
        feedback: fam('feedback'), calib: fam('calib'),
      },
      fontFamily: { body: 'var(--font-body)', display: 'var(--font-display)', sign: 'var(--font-sign)' },
      borderRadius: {
        none: '0',
        sm: 'var(--radius)',
        DEFAULT: 'var(--radius)',
        md: 'var(--radius)',
        lg: 'var(--radius)',
        xl: 'var(--radius)',
        '2xl': 'var(--radius)',
        '3xl': 'var(--radius)',
        theme: 'var(--radius)',
        full: '9999px',
      },
    },
  },
  plugins: [],
}
