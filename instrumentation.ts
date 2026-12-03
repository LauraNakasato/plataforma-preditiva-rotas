export async function register() {
    if (process.env.NEXT_RUNTIME === 'nodejs') {
        const { validarAmbienteSupabase } = await import('./src/lib/supabase/validateEnv');
        validarAmbienteSupabase();
    }
}

