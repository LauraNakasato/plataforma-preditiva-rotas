import type { NextConfig } from 'next';
import os from 'node:os';
import withPWAInit from '@ducanh2912/next-pwa';
import { validarAmbienteSupabase } from './src/lib/supabase/validateEnv';

// Bloqueia compilação (next build) e execução (next dev / next start) se faltar a chave privada do Supabase
validarAmbienteSupabase();

function obterIpsRedeLocal(): string[] {
  const interfaces = os.networkInterfaces();
  const ips: string[] = [];

  for (const lista of Object.values(interfaces)) {
    for (const item of lista || []) {
      if (item.family === 'IPv4' && !item.internal && item.address) {
        ips.push(item.address);
      }
    }
  }

  return ips;
}

const withPWA = withPWAInit({
  dest: 'public',
  disable: process.env.NODE_ENV === 'development',
  register: true,
});

const nextConfig: NextConfig = {
  turbopack: {}, // Linha adicionada para resolver o conflito e liberar o build
  devIndicators: false, // Oculta o botão redondo com o logo "N" do Next.js em modo dev
  allowedDevOrigins: obterIpsRedeLocal(), // Libera HMR/WebSocket de desenvolvimento na rede local (celular/Wi-Fi)
};

export default withPWA(nextConfig);