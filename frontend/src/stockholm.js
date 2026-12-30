// A time as the desk's clock says it: "30/12 12:06". What comes from the server is UTC, and is never shown raw.
export const stockholm = ts => ts ? new Date(ts).toLocaleString("sv-SE",
  { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
