import React, { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { addOrganizationByUrl } from '../api';
import { useLockBodyScroll } from '../hooks/useLockBodyScroll';
import { buttonPrimary, buttonSecondary, field } from './styles';

const EXAMPLES = ['facebook/react', 'pallets/flask', 'astral-sh/uv', 'fastapi/fastapi', 'tailwindlabs/tailwindcss'];

interface AddOrgDialogProps {
  onClose: () => void;
  onAdded: (owner: string) => void;
}

export const AddOrgDialog: React.FC<AddOrgDialogProps> = ({ onClose, onAdded }) => {
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useLockBodyScroll(true);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!url.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const response = await addOrganizationByUrl(url.trim(), name.trim() || undefined);
      onAdded(response.owner.toLowerCase());
    } catch (err: any) {
      setError(err.message || 'Could not add that organization.');
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[55] flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="add-org-title"
        onClick={(event) => event.stopPropagation()}
        className="max-h-full w-full max-w-lg overflow-y-auto rounded-xl border border-line bg-surface p-6 text-ink shadow-xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="add-org-title" className="font-display text-xl font-bold">Add an organization</h2>
            <p className="mt-1 text-sm text-muted">Paste the link to a project's issues page on GitHub.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:text-ink">
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={submit} className="mt-4 flex flex-col gap-4">
          <label className="flex flex-col gap-1.5 text-sm font-semibold">
            GitHub issues link
            <input
              type="url"
              required
              autoFocus
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="https://github.com/facebook/react/issues"
              className={`${field} font-normal`}
            />
          </label>
          <div className="flex flex-wrap gap-2" aria-label="Examples">
            {EXAMPLES.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => setUrl(`https://github.com/${example}/issues`)}
                className="min-h-[36px] rounded-full border border-line px-3 text-xs text-muted hover:text-ink"
              >
                {example}
              </button>
            ))}
          </div>
          <label className="flex flex-col gap-1.5 text-sm font-semibold">
            Name to show (optional)
            <input type="text" value={name} onChange={(event) => setName(event.target.value)} className={`${field} font-normal`} />
          </label>
          {error && <p role="alert" className="rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className={buttonSecondary}>Cancel</button>
            <button type="submit" disabled={busy || !url.trim()} className={buttonPrimary}>
              {busy ? 'Adding…' : 'Add organization'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
