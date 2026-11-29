import { useState } from "react";

/** Interromper a etapa do agente, com confirmação. Fora de uma etapa do agente fica indisponível. */
export function StopButton({ available, onStop }: { available: boolean; onStop: () => Promise<void> }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!available) {
    return (
      <button type="button" disabled title="Só dá para interromper enquanto o agente executa uma etapa">
        Interromper etapa
      </button>
    );
  }
  if (!confirming) {
    return (
      <button type="button" className="danger" onClick={() => setConfirming(true)}>
        Interromper etapa
      </button>
    );
  }
  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await onStop();
      setConfirming(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <span className="confirm" role="group" aria-label="Confirmar interrupção">
      <span>A sessão do agente será abortada. Você decide depois se continua ou abandona.</span>
      <button type="button" className="danger" onClick={confirm} disabled={busy}>
        {busy ? "Interrompendo…" : "Confirmar interrupção"}
      </button>
      <button type="button" onClick={() => setConfirming(false)} disabled={busy}>
        Voltar
      </button>
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </span>
  );
}
