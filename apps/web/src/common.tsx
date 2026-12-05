import type { ReactNode } from "react";
import nexusLogo from "./assets/nexus-logo.png";
import { errorText, formatDateTime } from "./copy";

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
  return <time dateTime={value}>{formatDateTime(value)}</time>;
}

export function Brand() {
  return (
    <div className="brand">
      <img
        className="brand-mark"
        src={nexusLogo}
        alt=""
        aria-hidden="true"
        width={34}
        height={34}
      />
      Nexus
    </div>
  );
}
