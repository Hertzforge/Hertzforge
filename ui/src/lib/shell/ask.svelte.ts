/**
 * The question asked before an act that takes something away, and what the app has to say when one
 * cannot be done: one box in the middle of the window (`AskBox`), the same in a browser and in the
 * desktop app. A window that draws none (`shown`) asks as it did, by the system's own box.
 */
export interface Question {
	title: string;
	/** What is asked or said: its first paragraph is the question, and one line follows another as written. */
	text: string;
	/** The act, in the button that does it; null for something to be read and closed. */
	ok: string | null;
	cancel: string;
}

class AskState {
	/** The box is drawn in this window. */
	shown = $state(false);
	question = $state.raw<Question | null>(null);
	private answered: ((yes: boolean) => void) | null = null;

	/** Resolves with the answer: false where another question takes its place. */
	put(question: Question): Promise<boolean> {
		this.answer(false);
		this.question = question;
		return new Promise((done) => (this.answered = done));
	}

	answer(yes: boolean): void {
		const done = this.answered;
		this.answered = null;
		this.question = null;
		done?.(yes);
	}
}

export const asking = new AskState();

/** Say why something was not done, where the person is looking. False where this window draws no box. */
export function tell(title: string, text: string): boolean {
	if (!asking.shown) return false;
	void asking.put({ title, text, ok: null, cancel: 'Close' });
	return true;
}
