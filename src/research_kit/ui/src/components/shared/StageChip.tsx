// the chip that names an entry's stage

// the chip that links an item to its stage, at the end of its row (cardStage)
export function StageChip({ chip, stageTitle, planned }: { chip: string; stageTitle: string; planned: boolean }) {
  return (
    <span
      data-chip={chip}
      title={stageTitle}
      className={
        "ml-auto rounded border bg-secondary px-1 font-mono whitespace-nowrap text-secondary-foreground " +
        (planned ? "border-dashed border-muted-foreground" : "border-transparent")
      }
    >
      {chip}
    </span>
  );
}
