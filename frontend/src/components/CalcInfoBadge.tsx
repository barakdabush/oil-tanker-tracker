"use client";

import { useEffect, useState } from "react";

export interface CalcInfoSection {
  heading: string;
  body: string;
  formula?: string;
}

export interface CalcInfoBadgeProps {
  title: string;
  subtitle?: string;
  rawData: string[];
  steps: CalcInfoSection[];
  liveNote?: string | null;
  ariaLabel?: string;
  size?: "sm" | "md";
}

/**
 * Clickable `?` methodology badge that opens a dark-themed explanation modal
 * detailing raw data inputs, exact conversion formulas, and optional live values.
 */
export default function CalcInfoBadge({
  title,
  subtitle,
  rawData,
  steps,
  liveNote,
  ariaLabel,
  size = "sm",
}: CalcInfoBadgeProps) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const dim = size === "md" ? 20 : 17;

  return (
    <>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
        title={`How ${title} is calculated`}
        aria-label={ariaLabel || `How ${title} is calculated`}
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: dim,
          height: dim,
          minWidth: dim,
          borderRadius: 999,
          border: "1px solid rgba(56, 189, 248, 0.42)",
          background: "rgba(56, 189, 248, 0.12)",
          color: "#7dd3fc",
          fontSize: size === "md" ? 11.5 : 10.5,
          fontWeight: 800,
          lineHeight: 1,
          cursor: "pointer",
          padding: 0,
          verticalAlign: "middle",
          flexShrink: 0,
        }}
      >
        ?
      </button>

      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={title}
          onClick={(e) => {
            e.stopPropagation();
            setOpen(false);
          }}
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 1000,
            background: "rgba(2, 6, 23, 0.72)",
            backdropFilter: "blur(3px)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 16,
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: "100%",
              maxWidth: 620,
              maxHeight: "85vh",
              overflowY: "auto",
              background: "#0f172a",
              border: "1px solid rgba(56, 189, 248, 0.35)",
              borderRadius: 14,
              padding: "18px 20px",
              boxShadow: "0 24px 60px rgba(0, 0, 0, 0.65)",
              color: "var(--text-primary)",
              textAlign: "left",
            }}
          >
            {/* Header */}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "flex-start",
                gap: 12,
                marginBottom: 12,
                paddingBottom: 10,
                borderBottom: "1px solid rgba(148, 163, 184, 0.18)",
              }}
            >
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      width: 22,
                      height: 22,
                      borderRadius: 999,
                      background: "rgba(56, 189, 248, 0.18)",
                      color: "#38bdf8",
                      fontSize: 12,
                      fontWeight: 800,
                    }}
                  >
                    ?
                  </span>
                  <h3 style={{ margin: 0, fontSize: 15.5, fontWeight: 700, color: "#f8fafc" }}>
                    {title}
                  </h3>
                </div>
                {subtitle && (
                  <p style={{ margin: "4px 0 0", fontSize: 12, color: "var(--text-muted)" }}>
                    {subtitle}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close explanation"
                style={{
                  background: "rgba(148, 163, 184, 0.12)",
                  border: "1px solid rgba(148, 163, 184, 0.24)",
                  color: "var(--text-secondary)",
                  borderRadius: 8,
                  padding: "4px 9px",
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                ✕
              </button>
            </div>

            {/* Raw Data Inputs */}
            <div
              style={{
                marginBottom: 14,
                padding: "10px 12px",
                borderRadius: 9,
                background: "rgba(2, 6, 23, 0.6)",
                border: "1px solid rgba(148, 163, 184, 0.16)",
              }}
            >
              <div
                style={{
                  fontSize: 11,
                  fontWeight: 700,
                  textTransform: "uppercase",
                  letterSpacing: 0.5,
                  color: "#38bdf8",
                  marginBottom: 6,
                }}
              >
                Raw Data Inputs
              </div>
              <ul
                style={{
                  margin: 0,
                  paddingLeft: 16,
                  fontSize: 12.5,
                  lineHeight: 1.5,
                  color: "var(--text-secondary)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                }}
              >
                {rawData.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>

            {/* Conversion Steps */}
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div
                style={{
                  fontSize: 11,
                  fontWeight: 700,
                  textTransform: "uppercase",
                  letterSpacing: 0.5,
                  color: "#34d399",
                }}
              >
                How It&apos;s Converted to This Result
              </div>
              {steps.map((step, idx) => (
                <div
                  key={idx}
                  style={{
                    padding: "10px 12px",
                    borderRadius: 9,
                    background: "rgba(30, 41, 59, 0.45)",
                    border: "1px solid rgba(148, 163, 184, 0.14)",
                  }}
                >
                  <div style={{ fontSize: 12.5, fontWeight: 700, color: "#e2e8f0", marginBottom: 4 }}>
                    {step.heading}
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)", lineHeight: 1.5 }}>
                    {step.body}
                  </div>
                  {step.formula && (
                    <div
                      style={{
                        marginTop: 7,
                        padding: "6px 9px",
                        borderRadius: 6,
                        background: "rgba(2, 6, 23, 0.75)",
                        border: "1px solid rgba(56, 189, 248, 0.2)",
                        fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
                        fontSize: 11,
                        color: "#7dd3fc",
                        whiteSpace: "pre-wrap",
                        wordBreak: "break-word",
                      }}
                    >
                      {step.formula}
                    </div>
                  )}
                </div>
              ))}
            </div>

            {/* Optional Live Readout */}
            {liveNote && (
              <div
                style={{
                  marginTop: 12,
                  padding: "9px 12px",
                  borderRadius: 9,
                  background: "rgba(16, 185, 129, 0.1)",
                  border: "1px solid rgba(16, 185, 129, 0.28)",
                  fontSize: 12,
                  color: "#a7f3d0",
                  lineHeight: 1.45,
                }}
              >
                <strong>Current live values:</strong> {liveNote}
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
