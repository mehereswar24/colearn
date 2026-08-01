"use client";
import { useState } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

function Pre({ children, ...props }: React.HTMLAttributes<HTMLPreElement>) {
  const [copied, setCopied] = useState(false);
  return (
    <pre {...props}>
      <button
        className="code-copy"
        onClick={(e) => {
          const pre = (e.target as HTMLElement).closest("pre");
          const code = pre?.querySelector("code")?.textContent ?? "";
          navigator.clipboard.writeText(code).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          });
        }}>
        {copied ? "Copied ✓" : "Copy"}
      </button>
      {children}
    </pre>
  );
}

export default function Markdown({ children }: { children: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeHighlight]}
        components={{
          pre: Pre,
          a: (props) => <a {...props} target="_blank" rel="noreferrer" />,
        }}>
        {children}
      </ReactMarkdown>
    </div>
  );
}
