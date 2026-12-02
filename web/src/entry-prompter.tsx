import { createRoot } from 'react-dom/client';
import './index.css';
import { Prompter } from './components/Prompter';
import { NoticeHost } from './components/Dialog';

document.body.classList.add('app-body');
createRoot(document.getElementById('root')!).render(<><Prompter /><NoticeHost /></>);
