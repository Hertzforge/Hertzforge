/** Where the focus goes when what had it is gone from the page. A person on the keys would else start again at the top of the window. */

/** After a form was run: at Sources the next one is open, for an event or a source is rarely the last; elsewhere what it answered is read first. */
export const afterRun = (now: { stage: number; open: boolean; preview: boolean }): 'form' | 'result' => (now.stage === 0 && now.open && !now.preview ? 'form' : 'result');

/** The button that started what has ended, or `instead` where it is gone or cannot be pressed. */
export const homeOf = (started: HTMLElement | null, instead: HTMLElement | null): HTMLElement | null => (started?.isConnected && !(started as HTMLButtonElement).disabled ? started : instead);
