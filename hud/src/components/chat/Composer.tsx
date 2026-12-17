/** The send box. */

import { useState } from "react";

import { useHud } from "../../state/store";
import { Button } from "../common/Button";

export function Composer() {
  const send = useHud((state) => state.send);
  const [text, setText] = useState("");

  const submit = async () => {
    const value = text;
    setText("");
    await send(value);
  };

  return (
    <form
      className="flex gap-2 border-t border-slate-800 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <input
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="Send a message"
        aria-label="message"
        className="flex-1 rounded border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-sky-600"
      />
      <Button type="submit" disabled={text.trim() === ""}>
        Send
      </Button>
    </form>
  );
}
