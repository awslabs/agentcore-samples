/**
 * The seat map for the buyer's performance: every seat in the house, with the buyer's seats
 * marked. It only shows the map; the agent chooses the seats and the backend holds them.
 *
 * Screen readers get one description of the buyer's seats instead of sixty seat boxes.
 */
import type { CSSProperties } from "react";
import type { SeatMap } from "./api.js";
import { formatMoney } from "./useHold.js";

export function SeatMapView({ map, seatsText }: { map: SeatMap; seatsText: string }) {
  return (
    <figure style={{ margin: "12px 0" }}>
      <div role="img" aria-label={`Seat map. Your seats are ${seatsText}.`} style={{ display: "inline-block" }}>
        <div aria-hidden="true" style={stage}>
          Stage
        </div>
        {map.rows.map((row) => (
          <div key={row.row} aria-hidden="true" style={rowStyle}>
            <span style={rowLabel}>{row.row}</span>
            {row.seats.map((seat) => (
              <span key={seat.id} style={{ display: "flex" }}>
                <span title={`Row ${row.row} seat ${seat.number}`} style={{ ...seatBox, ...seatColours[seat.state] }}>
                  {seat.number}
                </span>
                {seat.number === map.aisleAfter && <span style={aisle} />}
              </span>
            ))}
            <span style={rowPrice}>
              {row.zone}, {formatMoney(row.price.value, row.price.currency)}
            </span>
          </div>
        ))}
      </div>
      <figcaption aria-hidden="true" style={legend}>
        <span style={{ ...swatch, ...seatColours.yours }} /> Your seats
        <span style={{ ...swatch, ...seatColours.free, marginLeft: 12 }} /> Free
        <span style={{ ...swatch, ...seatColours.sold, marginLeft: 12 }} /> Sold
      </figcaption>
    </figure>
  );
}

const seatColours: Record<"free" | "sold" | "yours", CSSProperties> = {
  free: { background: "#fff", border: "1px solid #9bb5a6", color: "#2f4f3f" },
  sold: { background: "#e6e6e6", border: "1px solid #d0d0d0", color: "#999" },
  yours: { background: "#146c43", border: "1px solid #146c43", color: "#fff", fontWeight: 700 },
};
const stage: CSSProperties = {
  margin: "0 0 8px 24px",
  padding: "4px 0",
  textAlign: "center",
  background: "#f3f3f3",
  borderRadius: 6,
  color: "#555",
  fontSize: "0.85rem",
};
const rowStyle: CSSProperties = { display: "flex", alignItems: "center", gap: 3, marginBottom: 3 };
const rowLabel: CSSProperties = { width: 20, fontWeight: 600, color: "#555" };
const seatBox: CSSProperties = {
  width: 24,
  height: 24,
  borderRadius: 5,
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  fontSize: "0.7rem",
  boxSizing: "border-box",
};
const aisle: CSSProperties = { width: 14 };
const rowPrice: CSSProperties = { marginLeft: 8, color: "#555", fontSize: "0.85rem" };
const legend: CSSProperties = { display: "flex", alignItems: "center", gap: 4, marginTop: 6, color: "#555", fontSize: "0.85rem" };
const swatch: CSSProperties = { display: "inline-block", width: 12, height: 12, borderRadius: 3, boxSizing: "border-box" };
