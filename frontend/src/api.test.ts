import { afterEach, describe, expect, it, vi } from "vitest";
import { api, setAuditActor } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("central API client", () => {
  it("attaches the audit actor and typed JSON body to mutations", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: "p1" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setAuditActor("research-operator");

    await api.projects.create({
      name: "Example",
      description: null,
      priority: 1,
      status: "planned",
    });

    const [, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = new Headers(options.headers);
    expect(headers.get("X-Actor")).toBe("research-operator");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(String(options.body))).toMatchObject({ name: "Example" });
  });

  it("preserves structured backend validation errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          error: {
            code: "REQUEST_VALIDATION",
            message: "Invalid request.",
            details: [{ location: ["body", "name"], message: "Required" }],
          },
        }), { status: 422, headers: { "content-type": "application/json" } }),
      ),
    );

    await expect(api.projects.create({
      name: "",
      priority: 1,
      status: "planned",
    })).rejects.toMatchObject({
      status: 422,
      code: "REQUEST_VALIDATION",
      message: "Invalid request.",
    });
  });
});
