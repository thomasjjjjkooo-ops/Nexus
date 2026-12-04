import type { ReactNode } from "react";
import { displayTime, errorText } from "./copy";

export function ErrorBanner({ error }: { error: unknown }) {
  return (
    <p className="error-banner" role="alert">
      {errorText(error)}
    </p>
  );
}

export function Badge({
  children,
  tone = "muted",
}: {
  children: ReactNode;
  tone?: "good" | "bad" | "warn" | "muted";
}) {
  return (
    <span className="badge" data-tone={tone}>
      {children}
    </span>
  );
}

export function Timestamp({ value }: { value: string }) {
  return <time dateTime={value}>{displayTime.format(new Date(value))}</time>;
}

export function Brand() {
  return (
    <div className="brand">
      <span className="brand-mark" aria-hidden="true">
        N
      </span>
      Nexus
    </div>
  );
}
