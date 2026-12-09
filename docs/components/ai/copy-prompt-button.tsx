"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";

export function CopyPromptButton({ prompt }: { prompt: string }) {
  const [status, setStatus] = useState<"idle" | "copying" | "copied" | "error">("idle");

  async function copyPrompt() {
    setStatus("copying");
    try {
      await navigator.clipboard.writeText(prompt);
      setStatus("copied");
    } catch {
      setStatus("error");
    }
  }

  return (
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={copyPrompt}
        disabled={status === "copying"}
        className={buttonVariants({
          color: "secondary",
          size: "sm",
          className: "min-h-11 gap-2 [&_svg]:size-3.5 [&_svg]:text-fd-muted-foreground",
        })}
      >
        {status === "copied" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
        {status === "copying" ? "Copying…" : "Copy prompt"}
      </button>
      <span role="status" className="text-sm text-fd-muted-foreground">
        {status === "copied" && "Prompt copied."}
        {status === "error" && "Could not copy. Select and copy the prompt above."}
      </span>
    </div>
  );
}
