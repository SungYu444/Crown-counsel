// Read-only replay state. Replay moves a cursor over the *recorded* event
// sequence; it never re-executes tools, re-runs model calls, or contacts agents.

export interface ReplayState {
  index: number; // position within the (possibly filtered) ordered event list
  total: number;
  playing: boolean;
}

export type ReplayAction =
  | { type: "play" }
  | { type: "pause" }
  | { type: "next" }
  | { type: "prev" }
  | { type: "tick" }
  | { type: "jump"; index: number; force?: boolean }
  | { type: "total"; total: number }
  | { type: "reset" };

export const initialReplay: ReplayState = { index: 0, total: 0, playing: false };

const clamp = (i: number, total: number) => (total <= 0 ? 0 : Math.max(0, Math.min(total - 1, i)));

export function replayReducer(state: ReplayState, action: ReplayAction): ReplayState {
  switch (action.type) {
    case "play":
      if (state.total === 0) return state;
      // Restart from the beginning when play is pressed at the end.
      return { ...state, playing: true, index: state.index >= state.total - 1 ? 0 : state.index };
    case "pause":
      return { ...state, playing: false };
    case "next":
      return { ...state, playing: false, index: clamp(state.index + 1, state.total) };
    case "prev":
      return { ...state, playing: false, index: clamp(state.index - 1, state.total) };
    case "tick": {
      if (!state.playing) return state;
      const next = state.index + 1;
      if (next >= state.total) return { ...state, playing: false };
      return { ...state, index: next };
    }
    case "jump":
      // force: the total is about to change (filter switch); clamp when it arrives.
      return { ...state, playing: false,
               index: action.force ? Math.max(0, action.index) : clamp(action.index, state.total) };
    case "total":
      return { ...state, total: action.total, index: clamp(state.index, action.total),
               playing: action.total > 0 && state.playing };
    case "reset":
      return { ...initialReplay, total: state.total };
  }
}

export const REPLAY_PAGE = 200;

export function pageOffsetFor(index: number, pageSize = REPLAY_PAGE): number {
  return Math.floor(Math.max(0, index) / pageSize) * pageSize;
}
