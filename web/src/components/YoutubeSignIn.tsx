import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { attempt } from './Dialog';

/** Is this error the expired Google sign-in (as SlideBook's server words it)? */
export const needsSignIn = (error: string) => /google sign-in|invalid_grant|no google account/i.test(error);
/** Is this error the Facebook Page token that cannot reach Instagram (as StudioMate words it)? */
export const needsFacebookSignIn = (error: string) => /sign in to facebook|instagram permissions|no facebook page/i.test(error);

const PROVIDERS = {
  youtube: {
    start: '/api/youtube/signin', label: 'Sign in to YouTube', button: 'bg-red-600 hover:bg-red-500',
    waiting: 'Your browser opened Google. Sign in with the channel’s account; this carries on by itself as soon as it works…',
    idle: 'Opens Google in your browser. Use the same account as before (the one that owns the channel).',
  },
  facebook: {
    start: '/api/facebook/signin', label: 'Sign in to Facebook', button: 'bg-blue-600 hover:bg-blue-500',
    waiting: 'Your browser opened Facebook. Allow everything and pick Kaipp’s Café and its Instagram; this carries on by itself as soon as it works…',
    idle: 'Opens Facebook in your browser. Sign in as the Page owner and allow the Instagram permissions.',
  },
};

/** When a sign-in StudioMate holds has run out (Google for YouTube, Facebook for Instagram): one button opens the
 *  sign-in in the browser, then `retry` is called every few seconds until it works (the caller stops rendering this
 *  once it does), for up to five minutes. */
export function YoutubeSignIn({ error, retry, auto, onSignedIn, provider = 'youtube' }: {
  error: string; retry: () => Promise<boolean>; auto?: boolean; onSignedIn?: () => void; provider?: keyof typeof PROVIDERS;
}) {
  const p = PROVIDERS[provider];
  const [waiting, setWaiting] = useState(false);
  const tries = useRef(0);
  const opened = useRef(false);
  useEffect(() => {
    if (!waiting) return;
    tries.current = 0;
    const t = window.setInterval(() => {
      tries.current += 1;
      if (tries.current > 75) { setWaiting(false); return; }
      void retry().then(ok => { if (ok) { setWaiting(false); onSignedIn?.(); } });
    }, 4000);
    return () => window.clearInterval(t);
  }, [waiting, retry, onSignedIn]);
  const open = async () => {
    if (await attempt(api(p.start, { method: 'POST' }), 'Sign in')) setWaiting(true);
  };
  // `auto`: the sign-in window opens by itself the moment this appears (once), and the failed action runs again
  // through `onSignedIn` as soon as the sign-in works — for an Update that failed on an expired sign-in.
  useEffect(() => { if (auto && !opened.current) { opened.current = true; void open(); } }, [auto]);
  return (
    <div className="rounded border border-amber-600/60 bg-amber-950/30 p-3 flex flex-col gap-2 text-[12px]">
      <span className="text-amber-200">{error}</span>
      <div className="flex items-center gap-2">
        <button onClick={() => void open()} className={`px-3 py-1.5 rounded ${p.button} text-white text-[12px] font-semibold`}>{p.label}</button>
        <button onClick={() => void retry()} className="px-2 py-1 rounded border border-slate-600 text-[11px] text-slate-300 hover:border-slate-400">Try again</button>
      </div>
      <span className="text-[11px] text-slate-400">{waiting ? p.waiting : p.idle}</span>
    </div>
  );
}
