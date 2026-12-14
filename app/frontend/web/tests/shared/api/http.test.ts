import { describe, expect, it, vi } from "vitest";
import { fetchSnapshot } from "@src/shared/api/http";

describe("getClientId", () => {
  it("stays stable when sessionStorage is unavailable", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Date, "now").mockReturnValueOnce(1).mockReturnValueOnce(2);
    // The id is cached per module, so start from a fresh copy.
    vi.resetModules();
    const { getClientId } = await import("@src/shared/api/http");
    expect(getClientId()).toBe(getClientId());
  });
});

describe("fetchSnapshot", () => {
  it.each(["not JSON", "", "null"])("rejects an unusable 200 response (%j)", async (body) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body)));
    await expect(fetchSnapshot()).resolves.toMatchObject({
      kind: "error", status: 200, detail: { code: "INVALID_RESPONSE" },
    });
  });
});
