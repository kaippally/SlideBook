import { createRoot } from 'react-dom/client';
import './index.css';
import { VideoBrowser } from './components/VideoBrowser';

// One window (2026-12-03): the video editor opens first; the slide-book editor is its Slides tab.
document.body.classList.add('app-body');
createRoot(document.getElementById('root')!).render(<VideoBrowser />);
