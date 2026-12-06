import { useState } from "react";
import { language } from "./copy";

export function ConfigSnippet({ name, text }: { name: string; text: string }) {
  const [copyResult, setCopyResult] = useState<"copied" | "failed">();
  const zh = language === "zh-CN";

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopyResult("copied");
    } catch {
      setCopyResult("failed");
    }
  }

  return (
    <details className="network-diff">
      <summary>{name}</summary>
      <pre>{text}</pre>
      <button
        className="small-button"
        type="button"
        onClick={() => void copy()}
      >
        {zh ? "复制" : "Copy"}
      </button>
      {copyResult === "copied" && (
        <small role="status">{zh ? "已复制" : "Copied"}</small>
      )}
      {copyResult === "failed" && (
        <small role="status">
          {zh
            ? "请选择并手动复制上方文本。"
            : "Select and copy the text above."}
        </small>
      )}
    </details>
  );
}
