/**
 * Line icons for the controls. Inline SVG rather than unicode glyphs: emoji and
 * symbol fonts render at different weights and baselines on every platform, which
 * is most of why the old control bar looked uneven.
 */

const PATHS = {
  play: 'M7 5l11 7-11 7z',
  pause: 'M8 5v14M16 5v14',
  step: 'M6 5l9 7-9 7zM18 5v14',
  flag: 'M5 21V4M5 4h11l-2 4 2 4H5',
  ban: 'M12 3a9 9 0 100 18 9 9 0 000-18zM5.6 5.6l12.8 12.8',
  zap: 'M13 2L4 14h7l-1 8 9-12h-7z',
  alert: 'M12 3L2 20h20zM12 10v4M12 17.5v.01',
  layers: 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',
  download: 'M12 4v11M7 10l5 5 5-5M5 20h14',
  upload: 'M12 20V9M7 14l5-5 5 5M5 4h14',
  reset: 'M4 12a8 8 0 108-8H7M7 1L4 4l3 3',
  expand: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
  x: 'M6 6l12 12M18 6L6 18',
  chevron: 'M6 9l6 6 6-6',
  sidebar: 'M4 5h16v14H4zM15 5v14',
  chart: 'M5 20V11M12 20V5M19 20v-6',
  sliders: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4',
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 14 }: { name: IconName; size?: number }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill={name === 'play' || name === 'zap' ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
