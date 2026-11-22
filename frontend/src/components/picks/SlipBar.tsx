import { useEffect, useRef, useState } from 'react';
import { useSlipStore } from '../../store/slipStore';
import { Slip } from './Slip';
import '../../styles/Slip.css';

const WIDE_QUERY = '(min-width: 900px)';

/** True at the desktop breakpoint, where the slip is a side rail instead of a bar + sheet. */
export function useIsWideSlip(): boolean {
  const [wide, setWide] = useState(() => (typeof window === 'undefined' ? true : window.matchMedia(WIDE_QUERY).matches));
  useEffect(() => {
    const mq = window.matchMedia(WIDE_QUERY);
    const onChange = () => setWide(mq.matches);
    onChange();
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return wide;
}

/** Phone layout: fixed bar above the tab bar; Review opens the slip in a modal <dialog> sheet. */
export function SlipBar() {
  const singleCount = useSlipStore((s) => s.singles.length);
  const legCount = useSlipStore((s) => s.parlay?.legs.length ?? 0);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const empty = singleCount === 0 && legCount === 0;

  const open = () => dialogRef.current?.showModal();
  const close = () => dialogRef.current?.close();

  // Return focus to the bar button whenever the dialog closes (Close button or Esc).
  useEffect(() => {
    const d = dialogRef.current;
    if (!d) return;
    const onClose = () => buttonRef.current?.focus();
    d.addEventListener('close', onClose);
    return () => d.removeEventListener('close', onClose);
  }, []);

  return (
    <>
      {!empty && (
        <div className="slip-bar">
          <span>
            {singleCount} {singleCount === 1 ? 'single' : 'singles'} - {legCount} {legCount === 1 ? 'leg' : 'legs'}
          </span>
          <button ref={buttonRef} type="button" className="slip-bar__review" onClick={open}>
            Review
          </button>
        </div>
      )}
      <dialog ref={dialogRef} className="slip-sheet" aria-label="Slip">
        <button type="button" className="slip-sheet__close" onClick={close}>
          Close
        </button>
        <Slip />
      </dialog>
    </>
  );
}
