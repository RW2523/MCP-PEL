// The workspace's own line icons, drawn here: no icon package, nothing loaded from elsewhere.

const PATHS: Record<string, string> = {
  home: "M3 11 12 4l9 7M6 9.5V20h12V9.5M10 20v-5h4v5",
  chat: "M4 5h16v11H9l-5 4V5zM8 9h8M8 12h5",
  knowledge: "M12 3 2.5 8 12 13l9.5-5L12 3zM2.5 12 12 17l9.5-5M2.5 16 12 21l9.5-5",
  studio: "M4 5h16v14H4zM4 15l4.5-4 4 3.5 3-2.5L20 16M15.5 8.7h.01",
  structured: "M4 5h16v14H4zM4 10h16M10 10v9",
  automation: "M9.5 3h5v5h-5zM3 16h5v5H3zM16 16h5v5h-5zM12 8v4M5.5 16v-4h13v4",
  live: "M12 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8",
  tools: "M14.5 6.5a4 4 0 0 0-5.2 5.2L3.5 17.5l3 3 5.8-5.8a4 4 0 0 0 5.2-5.2l-2.6 2.6-2.5-.5-.5-2.5z",
  models: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
  settings: "M12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M5.6 18.4l2.2-2.2M16.2 7.8l2.2-2.2",
  sessions: "M3 5h18v11H3zM9 20h6M12 16v4",
  plus: "M12 5v14M5 12h14",
  attach: "M20 11.5 12 19.5a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L10 17a1.7 1.7 0 0 1-2.4-2.4l7.4-7.4",
  camera: "M4 8h3.5L9 5.5h6L16.5 8H20v11H4zM12 10.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
  send: "M21 3 10 14M21 3l-7 18-4-7-7-4z",
  check: "M5 12.5 10 17 19 7",
  close: "M6 6l12 12M18 6 6 18",
  file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  panel: "M4 5h16v14H4zM15 5v14",
  history: "M12 7v5l3.5 2M4.5 9A8 8 0 1 1 4 13M4 5v4h4",
  arrow: "M9 5l7 7-7 7",
  search: "M10.5 4a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM15.5 15.5 20 20",
  image: "M4 5h16v14H4zM4 16l5-4.5 3.5 3 2.5-2 5 4",
  shield: "M12 3 4 6v6c0 4.5 3.2 7.6 8 9 4.8-1.4 8-4.5 8-9V6z",
};

export function Icon({ name, className = "h-5 w-5" }: { name: string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={`shrink-0 ${className}`} fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={PATHS[name] ?? PATHS.tools} />
    </svg>
  );
}

/** The product's mark: a shield that holds a path. */
export function Logo({ className = "h-9 w-9" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={`shrink-0 ${className}`} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true" focusable="false">
      <path d="M16 3 4.5 8v8.5C4.5 23 9.300 27 16 29.500 22.700 27 27.500 23 27.500 16.500V8L16 3z" />
      <path d="M10.500 12 16 15l5.500-3M16 15v8.500M10.500 12v6.500l5.500 5 5.500-5V12" />
    </svg>
  );
}
