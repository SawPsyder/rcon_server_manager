import { Tooltip } from "recharts";
import type { TooltipProps } from "recharts";

type Coord = { x?: number; y?: number };
type Box = { x?: number; y?: number; width?: number; height?: number };

/** True when the hover sits on the right half of the plot. */
export function tooltipIsOnRightHalf(
  coordinate?: Coord,
  viewBox?: Box
): boolean {
  const x = Number(coordinate?.x);
  const left = Number(viewBox?.x);
  const width = Number(viewBox?.width);
  if (!Number.isFinite(x) || !Number.isFinite(width) || width <= 0) return false;
  const origin = Number.isFinite(left) ? left : 0;
  return x >= origin + width / 2;
}

/**
 * Recharts Tooltip that stays on the plot: right of the hover on the left
 * half, left of the hover on the right half. Also refuses to escape the
 * view box on Y so a tall overlay flips up instead of spilling off-canvas.
 */
export function BoundedTooltip(props: TooltipProps<number, string>) {
  const onRight = tooltipIsOnRightHalf(props.coordinate, props.viewBox);
  return (
    <Tooltip
      {...props}
      allowEscapeViewBox={{ x: false, y: false }}
      reverseDirection={{ x: onRight, y: false }}
      wrapperStyle={{
        zIndex: 20,
        outline: "none",
        pointerEvents: "none",
        ...props.wrapperStyle,
      }}
    />
  );
}
BoundedTooltip.displayName = "Tooltip";
