// Parts of one screen behind tabs. "All" shows every part below the next, as one page. Every part
// stays on the page while another is shown, so work in progress is never lost by looking elsewhere.

import { useState } from "react";
import type { ReactNode } from "react";

import { Icon } from "./icons";

export type Tab = { name: string; icon: string; shown: boolean; view: ReactNode };

export function Tabs({ label, about, tabs }: { label: string; about: string; tabs: Tab[] }) {
  const here = tabs.filter((t) => t.shown);
  const [chosen, setChosen] = useState("All");
  const names = ["All", ...here.map((t) => t.name)];
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600 dark:text-slate-300">{about}</p>
      {here.length > 1 && (
        <div role="group" aria-label={`Parts of ${label}`} className="flex flex-wrap gap-2">
          {names.map((n) => (
            <button key={n} type="button" aria-pressed={chosen === n} onClick={() => setChosen(n)}
              className={`inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-sm ${chosen === n ? "border-indigo-600 bg-indigo-600 font-medium text-white" : "border-slate-200 bg-white hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:hover:bg-slate-800"}`}>
              {n !== "All" && <Icon name={here.find((t) => t.name === n)?.icon ?? "tools"} className="h-4 w-4" />}{n}
            </button>
          ))}
        </div>
      )}
      {here.map((t) => <div key={t.name} hidden={chosen !== "All" && chosen !== t.name} className="space-y-4">{t.view}</div>)}
    </div>
  );
}
