import type { ButtonHTMLAttributes, ReactNode } from "react";

type IconButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  icon: ReactNode;
  label: string;
  size?: "sm" | "md" | "lg";
  variant?: "primary" | "secondary" | "danger";
};

export function IconButton({
  className,
  icon,
  label,
  size = "md",
  type = "button",
  variant = "secondary",
  ...props
}: IconButtonProps) {
  const classes = [
    "icon-button",
    `icon-button--${variant}`,
    `icon-button--${size}`,
    className
  ].filter(Boolean).join(" ");

  return (
    <button className={classes} title={label} aria-label={label} type={type} {...props}>
      {icon}
      <span>{label}</span>
    </button>
  );
}
