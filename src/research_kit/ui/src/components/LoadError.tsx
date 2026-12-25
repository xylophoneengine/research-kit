// said in the place of what could not be loaded, with a button to ask again
export function LoadError({
  what,
  error,
  retry,
  className = "text-sm",
}: {
  what: string;
  error: string;
  retry: () => void;
  className?: string;
}) {
  return (
    <p role="alert" className={className}>
      could not load {what}: {error}{" "}
      <button type="button" className="text-primary hover:underline" onClick={retry}>
        try again
      </button>
    </p>
  );
}
