import { describe, expect, it } from "vitest";

import { parseFrames } from "../src/api/events";

describe("the event stream parser", () => {
  it("parses one frame", () => {
    const { events, rest } = parseFrames(
      'event: text.delta\ndata: {"type":"text.delta","request_id":"r-1","ts":"t","data":{"delta":"hi"}}\n\n',
    );
    expect(rest).toBe("");
    expect(events).toHaveLength(1);
    expect(events[0].name).toBe("text.delta");
    expect(events[0].payload.data).toEqual({ delta: "hi" });
  });

  it("keeps a partial frame for the next chunk", () => {
    const { events, rest } = parseFrames('event: text.delta\ndata: {"a":1}');
    expect(events).toHaveLength(0);
    expect(rest).toContain("text.delta");
  });

  it("joins multi-line data", () => {
    const { events } = parseFrames(
      'event: text.delta\ndata: {"type":"text.delta",\ndata: "request_id":"r-1","ts":"t","data":{}}\n\n',
    );
    expect(events).toHaveLength(1);
    expect(events[0].payload.request_id).toBe("r-1");
  });

  it("ignores a frame whose data is not JSON", () => {
    const { events } = parseFrames("event: text.delta\ndata: not json\n\n");
    expect(events).toHaveLength(0);
  });

  it("parses several frames from one chunk", () => {
    const { events } = parseFrames(
      'event: a\ndata: {"type":"a"}\n\nevent: b\ndata: {"type":"b"}\n\n',
    );
    expect(events.map((event) => event.name)).toEqual(["a", "b"]);
  });
});
