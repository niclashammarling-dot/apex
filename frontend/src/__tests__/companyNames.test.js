import { afterEach, expect, it, vi } from "vitest";
import { COMPANY_NAMES, loadCompanyNames } from "../companyNames.js";

afterEach(() => { vi.unstubAllGlobals(); delete COMPANY_NAMES.ABBV; });

it("the index's names are put beside ours, and ours stand", async () => {
  vi.stubGlobal("fetch", url => Promise.resolve({ ok: url === "/api/ops/companies", json: () => Promise.resolve({ companies: { ABBV: "AbbVie", JNJ: "Johnson & Johnson" } }) }));
  const before = Object.keys(COMPANY_NAMES).length;
  expect(await loadCompanyNames()).toBe(before + 1);
  expect(COMPANY_NAMES.ABBV).toBe("AbbVie");
  expect(COMPANY_NAMES.JNJ).toBe("J&J");
});

it("a server that does not answer leaves the page as it was", async () => {
  vi.stubGlobal("fetch", () => Promise.resolve({ ok: false, status: 503 }));
  await expect(loadCompanyNames()).rejects.toThrow("503");
  expect(COMPANY_NAMES.ABBV).toBeUndefined();
});
