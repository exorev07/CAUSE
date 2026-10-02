import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// Leaflet's own CSS must load before ours so our overrides win.
import 'leaflet/dist/leaflet.css';
import App from './App';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
