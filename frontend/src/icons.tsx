const PATHS: Record<string, string> = {
  image: "M4 5h16v14H4z M4 15l4.5-4.5 4 4 2.5-2.5 5 5 M15.5 9.5h.01",
  video: "M3 6h13v12H3z M16 10l5-3v10l-5-3",
  audio: "M4 10v4 M8 6v12 M12 3v18 M16 7v10 M20 10v4",
  document: "M6 3h8l4 4v14H6z M14 3v4h4 M9 12h6 M9 16h6",
  search: "M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z M20 20l-4.6-4.6",
  close: "M6 6l12 12 M18 6L6 18",
  left: "M15 5l-7 7 7 7",
  right: "M9 5l7 7-7 7",
  plus: "M12 5v14 M5 12h14",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5 M16 4.5a3.5 3.5 0 0 1 0 6.5 M18 14.8c2 .7 3.2 2.5 3.5 5.2",
  graph: "M6 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M18 10a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M11 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M8.3 6.2l7.3 1 M7 7.8l3.2 8.3 M16.6 9.8l-4.4 6.6",
  grid: "M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z",
  list: "M8 6h12 M8 12h12 M8 18h12 M4 6h.01 M4 12h.01 M4 18h.01",
  timeline: "M12 3v18 M12 7h6 M12 12H6 M12 17h6",
  star: "M12 3.5l2.7 5.6 6.1.8-4.5 4.3 1.1 6.1-5.4-3-5.4 3 1.1-6.1L3.2 9.9l6.1-.8z",
  refresh: "M20 11a8 8 0 0 0-14.5-4L4 9 M4 4v5h5 M4 13a8 8 0 0 0 14.5 4L20 15 M20 20v-5h-5",
  trash: "M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13 M10 11v5 M14 11v5",
  folder: "M3 6h6l2 2h10v11H3z",
  up: "M12 19V5 M6 11l6-6 6 6",
  upload: "M12 16V4 M7 9l5-5 5 5 M4 16v4h16v-4",
  play: "M7 4l13 8-13 8z",
  pause: "M7 4v16 M17 4v16",
  face: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M8.5 10h.01 M15.5 10h.01 M8.5 14.5c1 1.2 2.2 1.8 3.5 1.8s2.5-.6 3.5-1.8",
  captions: "M3 5h18v14H3z M10 10.5c-1.6-1.4-3.5-.5-3.5 1.5s1.9 2.9 3.5 1.5 M17.5 10.5c-1.6-1.4-3.5-.5-3.5 1.5s1.9 2.9 3.5 1.5",
  pin: "M12 21s7-6.2 7-11.5a7 7 0 0 0-14 0C5 14.800 12 21 12 21z M12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  warn: "M12 4l9.5 16h-19z M12 10v4.5 M12 17.5h.01",
  download: "M12 4v12 M7 11l5 5 5-5 M4 20h16",
  storage: "M4 7h16v4H4z M4 13h16v4H4z M7 9h.01 M7 15h.01",
  library: "M12 7c4.4 0 8-1.3 8-3s-3.6-3-8-3-8 1.3-8 3 3.6 3 8 3z M4 4v6c0 1.7 3.6 3 8 3s8-1.3 8-3V4 M4 10v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  drive: "M3 15h18v5H3z M3 15l3-9h12l3 9 M17 17.5h.01 M14 17.5h.01",
  server: "M4 4h16v6H4z M4 14h16v6H4z M7 7h.01 M7 17h.01 M11 7h3 M11 17h3",
  cloud: "M7 18a4 4 0 0 1-.6-7.95A6 6 0 0 1 18 9.5a3.5 3.5 0 0 1 .5 7H7z",
  filter: "M4 5h16l-6 7v5l-4 2v-7z",
  lock: "M6 11h12v9H6z M9 11V8a3 3 0 0 1 6 0v3 M12 15v2",
  unlock: "M6 11h12v9H6z M9 11V8a3 3 0 0 1 5.8-1 M12 15v2",
  archive: "M4 5h16v4H4z M5 9v10h14V9 M10 13h4",
  stop: "M6 6h12v12H6z",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 7v5l3 2",
  shield: "M12 3l8 3v6c0 4.5-3.4 7.8-8 9-4.6-1.2-8-4.5-8-9V6z M9 12l2 2 4-4",
  usb: "M12 3v15 M12 18a2 2 0 1 0 0 4 2 2 0 0 0 0-4z M12 10l4-2V5 M12 13l-4-2V8 M14 5h4v3h-4z M7 7a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z M10 3h4l-2 3z",
  chevron: "M9 6l6 6-6 6",
  more: "M6 12h.01 M12 12h.01 M18 12h.01",
  fit: "M4 9V4h5 M20 9V4h-5 M4 15v5h5 M20 15v5h-5",
  eye: "M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  check: "M5 12l5 5 9-10",
};

export function Icon({ name, size = 18, fill = false }: { name: string; size?: number; fill?: boolean }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill={fill ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
