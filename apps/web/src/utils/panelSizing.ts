export type PanelSizeKey = "sidebar" | "inspector" | "bottom";

export const panelSizeDefaults: Record<PanelSizeKey, number> = {
  sidebar: 252,
  inspector: 340,
  bottom: 240,
};

export const panelSizeLimits: Record<PanelSizeKey, [number, number]> = {
  sidebar: [190, 420],
  inspector: [280, 560],
  bottom: [160, 520],
};

export function clampPanelSize(key: PanelSizeKey, value: number): number {
  const [minimum, maximum] = panelSizeLimits[key];
  return Math.min(maximum, Math.max(minimum, Math.round(value)));
}

export function loadPanelSize(key: PanelSizeKey): number {
  if (typeof window === "undefined") return panelSizeDefaults[key];
  const stored = Number(window.localStorage.getItem(`autodemand.panel.${key}`));
  return Number.isFinite(stored) && stored > 0
    ? clampPanelSize(key, stored)
    : panelSizeDefaults[key];
}

export function savePanelSize(key: PanelSizeKey, value: number): void {
  window.localStorage.setItem(
    `autodemand.panel.${key}`,
    String(clampPanelSize(key, value)),
  );
}
