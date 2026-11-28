// Shared class names for the redesigned screens. Colors come from the tokens in index.css.
const button =
  'inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg px-4 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-60';

export const buttonPrimary = `${button} bg-primary text-white hover:bg-primary-hover`;
export const buttonSecondary = `${button} border border-line-strong bg-surface text-ink hover:bg-ground`;
export const buttonLink = 'inline-flex min-h-[44px] items-center gap-1.5 text-sm font-semibold text-link underline-offset-4 hover:underline';
export const field =
  'min-h-[44px] rounded-lg border border-line-strong bg-surface px-3 text-sm text-ink placeholder:text-muted';
export const panel = 'rounded-xl border border-line bg-surface';
export const pageTitle = 'font-display text-[28px] font-bold leading-tight sm:text-[32px]';
