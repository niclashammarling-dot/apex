import ReactDOM from "react-dom";

export function TipRow({ label, value, color = "var(--t-text-1)" }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 28, marginTop: 4 }}>
      <span style={{ color: "var(--t-text-2)" }}>{label}</span>
      <span style={{ color, fontWeight: 600 }}>{value}</span>
    </div>
  );
}

export function TipHeader({ children }) {
  return <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 8 }}>{children}</div>;
}

// Drawn inside the terminal's root, not the page body: the terminal's colours are variables of that element, and outside
// it they resolve to nothing (05-13 wrote the colours out by hand here for that reason, and they drifted from the theme).
export default function HoverTooltip({ pos, children }) {
  if (!pos || !children) return null;
  return ReactDOM.createPortal(
    <div style={{
      position: "fixed", left: pos.x + 14, top: pos.y - 10, zIndex: 9999,
      background: "var(--t-bg-3)", border: "1px solid var(--t-text-3)", color: "var(--t-text-1)",
      fontFamily: "var(--mono)", fontSize: 14,
      borderRadius: 4, padding: "12px 16px", pointerEvents: "none",
      boxShadow: "0 4px 16px rgba(0,0,0,0.6)", minWidth: 260,
    }}>
      {children}
    </div>,
    document.querySelector(".t-root") ?? document.body
  );
}
