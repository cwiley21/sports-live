import { useEffect, useId, useRef } from 'react';
import type { ReactNode, RefObject } from 'react';

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  body: ReactNode;
  primaryLabel: string;
  variant?: 'primary' | 'danger';
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
  returnFocusRef?: RefObject<HTMLElement | null>;
}

/**
 * Shared confirmation dialog (native <dialog>, same showModal pattern as SlipBar).
 * Focus starts on Cancel; Escape and Cancel call onCancel; backdrop click does nothing.
 */
export function ConfirmDialog({
  open,
  title,
  body,
  primaryLabel,
  variant = 'primary',
  busy = false,
  error = null,
  onConfirm,
  onCancel,
  returnFocusRef,
}: ConfirmDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const busyRef = useRef(busy);
  const cancelHandler = useRef(onCancel);
  const titleId = useId();
  const bodyId = useId();

  busyRef.current = busy;
  cancelHandler.current = onCancel;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      cancelRef.current?.focus();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    // Escape fires `cancel`; keep the dialog up while a request is in flight.
    const onNativeCancel = (event: Event) => {
      event.preventDefault();
      if (!busyRef.current) cancelHandler.current();
    };
    const onClose = () => {
      returnFocusRef?.current?.focus();
    };
    dialog.addEventListener('cancel', onNativeCancel);
    dialog.addEventListener('close', onClose);
    return () => {
      dialog.removeEventListener('cancel', onNativeCancel);
      dialog.removeEventListener('close', onClose);
    };
  }, [returnFocusRef]);

  return (
    <dialog
      ref={dialogRef}
      className="admin-dialog"
      aria-labelledby={titleId}
      aria-describedby={bodyId}
    >
      <h2 id={titleId}>{title}</h2>
      <div id={bodyId} className="admin-status">
        {body}
      </div>
      {error ? (
        <p className="admin-status admin-status--error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="admin-dialog__footer">
        <button
          type="button"
          ref={cancelRef}
          className="admin-btn"
          disabled={busy}
          onClick={onCancel}
        >
          Cancel
        </button>
        <button
          type="button"
          className={variant === 'danger' ? 'admin-btn admin-btn--danger' : 'admin-btn admin-btn--primary'}
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? 'Saving...' : primaryLabel}
        </button>
      </div>
    </dialog>
  );
}
