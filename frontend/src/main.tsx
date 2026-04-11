import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';

const projectId = import.meta.env.VITE_WALLETCONNECT_PROJECT_ID;
console.log('[Tokenlyfy] main.tsx loaded', projectId ? 'has project id' : 'no project id');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
