interface EmptyProps {
  children: string;
}

/** What a panel shows when it has nothing in it. */
export function Empty({ children }: EmptyProps) {
  return (
    <p className="px-3 py-6 text-center text-sm text-slate-500">{children}</p>
  );
}
