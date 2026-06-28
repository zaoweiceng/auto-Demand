import { describe, expect, it } from "vitest";

import { formatApiErrorDetail } from "./api";

describe("formatApiErrorDetail", () => {
  it("keeps string details readable", () => {
    expect(formatApiErrorDetail("能力目录中已存在相同条目", "Conflict")).toBe(
      "能力目录中已存在相同条目",
    );
  });

  it("formats FastAPI validation details", () => {
    expect(
      formatApiErrorDetail(
        [
          {
            loc: ["body", "status"],
            msg: "Input should be 'ready' or 'needs_review'",
            type: "literal_error",
          },
        ],
        "Unprocessable Entity",
      ),
    ).toBe("status: Input should be 'ready' or 'needs_review'");
  });

  it("formats object messages without leaking object coercion", () => {
    expect(formatApiErrorDetail({ message: "保存失败" }, "Bad Request")).toBe(
      "保存失败",
    );
  });
});
