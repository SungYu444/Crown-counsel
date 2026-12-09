import { createContext, useContext, useState, type ReactNode } from "react";

interface Prefs {
  includeDemo: boolean;
  setIncludeDemo: (v: boolean) => void;
}

const PrefsContext = createContext<Prefs>({ includeDemo: true, setIncludeDemo: () => {} });
const KEY = "afr.includeDemo";

export function PrefsProvider({ children }: { children: ReactNode }) {
  const [includeDemo, setState] = useState<boolean>(() => localStorage.getItem(KEY) !== "false");
  const setIncludeDemo = (v: boolean) => {
    localStorage.setItem(KEY, String(v));
    setState(v);
  };
  return <PrefsContext.Provider value={{ includeDemo, setIncludeDemo }}>{children}</PrefsContext.Provider>;
}

export const usePrefs = () => useContext(PrefsContext);
