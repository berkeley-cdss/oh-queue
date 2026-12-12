import { describe, expect, it, vi } from "vitest";
import { applyFilter, type Filter, type Ticket } from "./state";

// state.ts imports notification helpers from common.js, which loads
// sweetalert2 and the app; applyFilter needs none of them.
vi.mock("./common", () => ({
  cancelNotification: vi.fn(),
  notifyUser: vi.fn(),
  playNewTicketSound: vi.fn(),
}));

const noFilter: Filter = {
  assignment_id: null,
  location_id: null,
  question: null,
};

function ticket(
  id: number,
  assignment_id: number,
  location_id: number,
  question: string,
): Ticket {
  return { id, assignment_id, location_id, question } as Ticket;
}

const tickets = [
  ticket(1, 10, 100, "1"),
  ticket(2, 10, 200, "2"),
  ticket(3, 20, 100, "1"),
  ticket(4, 20, 200, "3a"),
];

function ids(filter: Partial<Filter>): Array<number> {
  return applyFilter({ ...noFilter, ...filter }, tickets).map((t) => t.id);
}

describe("applyFilter", () => {
  it("keeps every ticket when nothing is selected", () => {
    expect(ids({})).toEqual([1, 2, 3, 4]);
  });

  it("treats the empty options as no filter", () => {
    // "Any Assignment", "Any Location" and a cleared question box are "".
    expect(ids({ assignment_id: "", location_id: "", question: "" })).toEqual([
      1, 2, 3, 4,
    ]);
  });

  it("filters by assignment", () => {
    expect(ids({ assignment_id: "10" })).toEqual([1, 2]);
  });

  it("filters by location", () => {
    expect(ids({ location_id: "200" })).toEqual([2, 4]);
  });

  it("filters by question", () => {
    expect(ids({ question: "1" })).toEqual([1, 3]);
  });

  it("matches the question exactly", () => {
    expect(ids({ question: "3" })).toEqual([]);
    expect(ids({ question: "3A" })).toEqual([]);
  });

  it("combines filters", () => {
    expect(ids({ assignment_id: "20", location_id: "100" })).toEqual([3]);
    expect(ids({ assignment_id: "10", question: "2" })).toEqual([2]);
    expect(
      ids({ assignment_id: "20", location_id: "200", question: "3a" }),
    ).toEqual([4]);
  });

  it("returns nothing when no ticket matches", () => {
    expect(
      ids({ assignment_id: "10", location_id: "100", question: "2" }),
    ).toEqual([]);
    expect(ids({ assignment_id: "99" })).toEqual([]);
  });

  it("keeps the tickets' order", () => {
    const reversed = [...tickets].reverse();
    const filtered = applyFilter({ ...noFilter, location_id: "100" }, reversed);
    expect(filtered.map((t) => t.id)).toEqual([3, 1]);
  });

  it("doesn't change the list it was given", () => {
    const copy = [...tickets];
    applyFilter({ ...noFilter, assignment_id: "10" }, copy);
    expect(copy).toEqual(tickets);
  });
});
