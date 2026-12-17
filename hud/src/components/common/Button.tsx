import type { ButtonHTMLAttributes } from "react";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  tone?: "plain" | "approve" | "deny";
}

/**
 * One button, three tones.
 *
 * The approve and deny tones are the ones the permission panel uses. The
 * panel has exactly two of them, and they are the only actions it offers.
 */
export function Button({ tone = "plain", className = "", ...rest }: ButtonProps) {
  const tones: Record<string, string> = {
    plain:
      "bg-slate-700 text-slate-100 hover:bg-slate-600 disabled:bg-slate-800 disabled:text-slate-500",
    approve:
      "bg-emerald-700 text-white hover:bg-emerald-600 disabled:bg-emerald-900 disabled:text-emerald-950",
    deny: "bg-rose-800 text-white hover:bg-rose-700 disabled:bg-rose-950 disabled:text-rose-900",
  };
  return (
    <button
      type="button"
      className={`rounded px-3 py-1.5 text-sm font-medium ${tones[tone]} ${className}`}
      {...rest}
    />
  );
}
