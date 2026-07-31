import type { HTMLAttributes, ReactNode } from "react";

export type BadgeTone = "neutral" | "info" | "primary" | "success" | "warning" | "danger";

type BadgeProps = HTMLAttributes<HTMLSpanElement> & {
  children: ReactNode;
  size?: "sm" | "md";
  tone?: BadgeTone;
};

export function Badge({
  children,
  className,
  size = "md",
  tone = "neutral",
  ...props
}: BadgeProps) {
  const classes = [
    "badge",
    `badge--${size}`,
    `badge--${tone}`,
    className
  ].filter(Boolean).join(" ");

  return (
    <span className={classes} {...props}>
      {children}
    </span>
  );
}
