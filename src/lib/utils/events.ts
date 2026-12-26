// Stand-ins for the on:event|preventDefault and on:event|stopPropagation modifiers.
export const preventDefault = <E extends Event>(handler?: (this: unknown, event: E) => unknown) =>
	function (this: unknown, event: E) {
		event.preventDefault();
		return handler?.call(this, event);
	};

export const stopPropagation = <E extends Event>(handler?: (this: unknown, event: E) => unknown) =>
	function (this: unknown, event: E) {
		event.stopPropagation();
		return handler?.call(this, event);
	};
