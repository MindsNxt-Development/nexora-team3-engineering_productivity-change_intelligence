interface StateMessageProps {
  title: string;
  description: string;
  tone?: "default" | "error";
}

export function StateMessage({ title, description, tone = "default" }: StateMessageProps) {
  return (
    <section className="panel">
      <h1>{title}</h1>
      <p className={tone === "error" ? "error-text" : "muted"}>{description}</p>
    </section>
  );
}
