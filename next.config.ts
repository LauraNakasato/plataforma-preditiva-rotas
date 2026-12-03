import type { NextConfig } from 'next';
import withPWAInit from '@ducanh2912/next-pwa';
import { validarAmbienteSupabase } from './src/lib/supabase/validateEnv';

// Bloqueia compilação (next build) e execução (next dev / next start) se faltar a chave privada do Supabase
validarAmbienteSupabase();

const withPWA = withPWAInit({
  dest: 'public',
  disable: process.env.NODE_ENV === 'development',
  register: true,
});

const nextConfig: NextConfig = {
  turbopack: {}, // Linha adicionada para resolver o conflito e liberar o build
};

export default withPWA(nextConfig);