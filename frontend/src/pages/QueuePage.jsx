import { QueueBoard } from "../components/queue/QueueBoard";
import { PageHeader } from "../components/ui/Feedback";
import { useClinic } from "../context/ClinicContext";

export function QueuePage() {
  const { clinic } = useClinic();

  return (
    <div className="space-y-6">
      <PageHeader
        title="OPD Queue & Walk-Ins"
        subtitle={`Live front-desk token desk and fee tracking for ${clinic?.name || "clinic"}`}
      />
      <QueueBoard />
    </div>
  );
}
