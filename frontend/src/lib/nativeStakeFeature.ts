/** Native stake mutations stay hidden unless an operator explicitly opts in. */
export function nativeStakeActionsEnabled(value: unknown): boolean {
  return value === '1';
}
