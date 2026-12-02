// XWSpace helpers on window.XWSpace (components/bundle.js). Plain JavaScript; these types are documentation.
// The components themselves are CSS classes in components/bundle.css; see each components/<Comp>/README.md.

export interface Disposable { destroy(): void }

export interface StarfieldOptions {
  /** Stars per square pixel. Default 0.00012. */
  density?: number;
  /** Largest pointer offset in px. Capped at 12. Default 12. */
  parallax?: number;
  /** Element that receives pointer moves. Default: the canvas parent. */
  pointerTarget?: HTMLElement;
  /** Star colour. Default: the canvas-muted token. */
  color?: string;
  /** Seed for a repeatable layout. Default 7. */
  seed?: number;
}
/** Draws a still, layered starfield on a canvas that follows the pointer by 12px at most. Use inside Hero and ExplorerStage. */
export declare function starfield(canvas: HTMLCanvasElement, options?: StarfieldOptions): Disposable & { redraw(): void };

export interface CountUpOptions {
  /** Start value. Default: the element's data-value, or 0. */
  from?: number;
  decimals?: number;
  /** Unit after a no-break space, for example "km". */
  unit?: string;
  /** Default "en-GB". */
  locale?: string;
  /** Milliseconds. Default --xw-dur-slow (400). */
  duration?: number;
}
/** Moves a number to a new value when the value changes. Instant with reduced motion. Never inside aria-live. */
export declare function countUp(element: HTMLElement, to: number, options?: CountUpOptions): void;

export interface PanelOptions { onOpen?(): void; onClose?(): void }
/** Opens and closes a DetailPanel with the Web Animations API and returns focus to the opener. */
export declare function panel(element: HTMLElement, options?: PanelOptions): Disposable & {
  open(opener?: HTMLElement): void;
  close(): Promise<void>;
};

export interface ExplorerOptions {
  /** First breadcrumb label. Default: data-root on the stage, or "Overview". */
  rootLabel?: string;
  /** Drill-in zoom factor. Default 2.4. */
  zoom?: number;
  onSelect?(node: HTMLButtonElement): void;
  onReset?(): void;
}
/** Adds pan, drill-in, breadcrumb and readout behaviour to an ExplorerStage. */
export declare function explorer(stage: HTMLElement, options?: ExplorerOptions): Disposable & {
  select(node: HTMLButtonElement): void;
  reset(): void;
};

/** The hero entrance timeline. Needs gsap and SplitText 3.13 on the page; otherwise play() does nothing. */
export declare function heroEntrance(hero: HTMLElement): { play(): void; revert(): void };

export interface StaggeredMenuOptions {
  /** The menu button. Gets aria-expanded and receives focus on close. */
  opener?: HTMLElement;
  /** A .xw-scrim element. A click on it closes the menu. */
  scrim?: HTMLElement;
}
/** Opens a NavMenu as one sequence (panel, then links 30 ms apart), traps focus while open, closes on Escape. */
export declare function staggeredMenu(nav: HTMLElement, options?: StaggeredMenuOptions): Disposable & {
  open(): void;
  close(): Promise<void>;
};

export interface ThemeToggleOptions {
  /** Keep the choice in localStorage. Default false: each page opens in the theme set on <html> (dark). */
  remember?: boolean;
  /** localStorage key when remember is true. Default "xw-theme". */
  storageKey?: string;
}
/** Switches data-theme on <html> between dark and light in one click, cross-fades the colours once, prints in light. */
export declare function themeToggle(button: HTMLButtonElement, options?: ThemeToggleOptions): Disposable & {
  set(theme: "dark" | "light"): void;
};

export interface ReportEntranceOptions {
  /** The key figures row. Default: .xw-report-figures. */
  figures?: HTMLElement;
}
/** The one entrance of a screen report: photo settles, header text and figure rise, [data-count] numbers count up once. Web Animations API only. */
export declare function reportEntrance(header: HTMLElement, options?: ReportEntranceOptions): { play(): void };

/** Each DataTable meter fills once from its earlier value to its new value when its row comes into view. Still with reduced motion. */
export declare function meters(root?: HTMLElement | Document): Disposable;

/** Under 560px, opens the data table of each Chart (the CSS hides the plot). */
export declare function compactCharts(root?: HTMLElement | Document): Disposable;

export interface SectionNavOptions {
  /** Element that holds the report sections. Default: .xw-report, else the document. */
  root?: HTMLElement;
}
/** Builds the SectionNav links from section[id] headings when the list is empty, and marks the section in view with aria-current. */
export declare function sectionNav(nav: HTMLElement, options?: SectionNavOptions): Disposable;

/** Runs fn once when the element enters the view, before printing, or at once with reduced motion. Sets data-xw-in-view. */
export declare function whenInView(element: HTMLElement, fn: () => void, options?: { rootMargin?: string }): Disposable & { run(): void };

/** Fades an element out, runs fn to change its content, and fades it back in. */
export declare function fadeSwap(element: HTMLElement, fn: () => void): void;

export interface CanvasFrame { w: number; h: number; dpr: number; t: number; dt: number; enter: number }
/** Frame loop for a canvas motion graphic: screen scaling, stop when hidden, one still frame with reduced motion. */
export declare function canvasLoop(canvas: HTMLCanvasElement, draw: (ctx: CanvasRenderingContext2D | WebGLRenderingContext, frame: CanvasFrame) => void, options?: { context?: WebGLRenderingContext; enter?: number; onResize?(frame: CanvasFrame): void }): Disposable & { frame: CanvasFrame; redraw(): void; pause(paused: boolean): void };

export interface OrbitItem { key: string; name: string; value: number; /** 0 to 1: the part drawn in data-1. */ share?: number }
export interface DataOrbitOptions {
  items: OrbitItem[];
  /** The central body is picked at random from this list each time the page opens. */
  images?: { src: string; credit: string }[];
  /** Element that receives the credit line of the picked image. */
  credit?: HTMLElement;
  host?: HTMLElement; bodyScale?: number; unit?: string; label?: string; labels?: number; tilt?: number; squash?: number;
  onSelect?(item: OrbitItem): void;
}
/** Banner where each moon is one data item. Also dispatches the bubbling event xw:orbit-select. */
export declare function dataOrbit(canvas: HTMLCanvasElement, options: DataOrbitOptions): Disposable & { image: { src: string; credit: string } | null; redraw(): void };

export interface RankedItem { key: string; name: string; values: number[]; /** Shown value, when one record can count in both values. */ total?: number }
/** Bars that grow on view and move to their new rank when values change. */
export declare function rankedBars(element: HTMLElement, options: { items: RankedItem[]; selected?: string; rowHeight?: number; colors?: string[]; onSelect?(key: string): void }): Disposable & { update(items: RankedItem[]): void; select(key: string): void };

export interface UnitGroup { key?: string; name: string; value: number; color: string }
/** Dots that each stand for one unit, grouped in columns. */
export declare function unitChart(element: HTMLElement, options: { groups: UnitGroup[]; units?: number; unit?: string }): Disposable & { update(groups: UnitGroup[]): void };

/** A table where bubble area shows each value. */
export declare function bubbleMatrix(element: HTMLElement, options: { columns: string[]; rows: { name: string; values: number[] }[]; corner?: string }): Disposable;

export interface DumbbellItem { name: string; a: number; b: number }
/** Two values per row on one axis, with markers that slide when values change. */
export declare function dumbbell(element: HTMLElement, options: { items: DumbbellItem[]; names?: [string, string]; max?: number; suffix?: string }): Disposable & { update(items: DumbbellItem[]): void };

/** Lines rise out of masks. Direct child spans are the lines. on: 'view' waits for the element to enter the view. */
export declare function kineticTitle(element: HTMLElement, options?: { on?: 'load' | 'view'; stagger?: number; delay?: number }): Disposable & { play(): void };
/** Letters pass through accented forms and settle. The real text stays in aria-label. */
export declare function scrambleText(element: HTMLElement, options?: { on?: 'view' | 'hover' | 'load'; duration?: number }): Disposable & { play(): void };
/** Sticky chapters that slide over each other. Uses GSAP ScrollTrigger when present, else a native loop. */
export declare function scrollChapters(element: HTMLElement, options?: { engine?: 'auto' | 'native' }): Disposable;
/** A dark copy of a title, clipped to a round element or to a circle from a function. */
export declare function lensTitle(title: HTMLElement, source: HTMLElement | (() => { x: number; y: number; r: number } | null)): Disposable & { update(): void };
/** A large detail follows the pointer over items with data-detail. Focus shows it too. */
export declare function pointerDetail(stage: HTMLElement, options?: { output?: HTMLElement }): Disposable;
/** WebGL glyphs with lit, glass-like edges. The canvas hides without WebGL. */
export declare function glassField(canvas: HTMLCanvasElement, options?: { glyphs?: string; count?: number }): Disposable & { redraw(): void };
/** Dotted rings joined by lines. */
export declare function orbitDiagram(element: HTMLElement, options: { nodes: string[]; label?: string; height?: number; ring?: number; /** Rings do not turn. Use it when the diagram is not the page signature. */ still?: boolean }): Disposable;

/** A visible Pause motion button. Sets data-xw-motion on html, stops canvas loops and CSS spins, and remembers the choice. */
export declare function motionToggle(button: HTMLButtonElement): Disposable;

declare global {
  interface Window {
    XWSpace: {
      starfield: typeof starfield;
      countUp: typeof countUp;
      panel: typeof panel;
      explorer: typeof explorer;
      heroEntrance: typeof heroEntrance;
      staggeredMenu: typeof staggeredMenu;
      themeToggle: typeof themeToggle;
      reportEntrance: typeof reportEntrance;
      sectionNav: typeof sectionNav;
      meters: typeof meters;
      compactCharts: typeof compactCharts;
      whenInView: typeof whenInView;
      fadeSwap: typeof fadeSwap;
      canvasLoop: typeof canvasLoop;
      dataOrbit: typeof dataOrbit;
      rankedBars: typeof rankedBars;
      unitChart: typeof unitChart;
      bubbleMatrix: typeof bubbleMatrix;
      dumbbell: typeof dumbbell;
      kineticTitle: typeof kineticTitle;
      scrambleText: typeof scrambleText;
      scrollChapters: typeof scrollChapters;
      lensTitle: typeof lensTitle;
      pointerDetail: typeof pointerDetail;
      glassField: typeof glassField;
      orbitDiagram: typeof orbitDiagram;
      motionToggle: typeof motionToggle;
    };
  }
}
