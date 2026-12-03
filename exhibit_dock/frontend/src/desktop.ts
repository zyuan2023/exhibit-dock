/**
 * The desktop app's bridge (mac/exhibit_dock_app.py). Google refuses its sign-in page
 * inside an app window, so Google's address opens in the default browser; Google then
 * returns to this app's local server, which finishes the connection. In a plain browser
 * tab (development) the page simply goes there.
 */
type DesktopBridge = { open_in_browser: (url: string) => Promise<boolean> };

export function openOutside(url: string): void {
  const bridge = (window as unknown as { pywebview?: { api?: DesktopBridge } }).pywebview?.api;
  if (bridge?.open_in_browser) {
    void bridge.open_in_browser(url);
    return;
  }
  window.location.assign(url);
}
