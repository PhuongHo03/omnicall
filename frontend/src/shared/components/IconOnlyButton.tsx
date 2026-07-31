import type { ButtonHTMLAttributes, ReactNode } from "react";

type IconOnlyButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  icon: ReactNode;
  label: string;
  size?: "sm" | "md" | "lg";
  variant?: "default" | "danger";
};

export function IconOnlyButton({
  className,
  icon,
  label,
  size = "sm",
  type = "button",
  variant = "default",
  ...props
}: IconOnlyButtonProps) {
  const classes = [
    "icon-only-button",
    `icon-only-button--${size}`,
    variant === "danger" ? "icon-only-button--danger" : "",
    className
  ].filter(Boolean).join(" ");

  return (
    <button
      className={classes}
      title={label}
      aria-label={label}
      type={type}
      {...props}
    >
      {icon}
    </button>
  );
}
