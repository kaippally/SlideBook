import { useEffect, useState } from 'react';
import { api, subscribe } from './api';
import type { VideoItem } from './types';
import { notify } from '../components/Dialog';

/** The Videos library, live over the window's WebSocket. */
export function useVideos(): VideoItem[] {
  const [list, setList] = useState<VideoItem[]>([]);
  useEffect(() => {
    api<VideoItem[]>('/api/videos').then(setList).catch(() => {});
    return subscribe(msg => {
      // A finished job may have scored a video's virality: the library shows it.
      if (msg.type === 'job' && msg.job?.status === 'done') api<VideoItem[]>('/api/videos').then(setList).catch(() => {});
      if (msg.type === 'video') {
        setList(prev => {
          const i = prev.findIndex(v => v.id === msg.video.id);
          if (i === -1) return [msg.video, ...prev];
          const next = prev.slice(); next[i] = msg.video; return next;
        });
      }
      if (msg.type === 'videoGone') setList(prev => prev.filter(v => v.id !== msg.videoId));
      if (msg.type === 'videoError') notify(msg.error, 'error');
      if (msg.type === 'videoClip') notify(`Clip saved: ${msg.path}`);
    });
  }, []);
  return list;
}
