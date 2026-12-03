
import { supabase } from "../lib/supabase";

export interface ZonaRisco {
    id: number;
    latitude: number;
    longitude: number;
    tipo_risco: string;
}

export async function buscarZonasRisco(): Promise<ZonaRisco[]> {
    try {
        const { data, error } = await supabase
            .from("zonas_risco")
            .select("id, latitude, longitude, tipo_risco");

        if (error) {
            console.error(
                "[SUPABASE] Erro ao buscar zonas de risco:",
                error
            );
            return [];
        }

        console.log(
            `[SUPABASE] ${data.length} zonas encontradas.`,
            data
        );

        if (data.length === 0) {
            console.warn("[SUPABASE] A tabela está vazia.");
        }

        return data as ZonaRisco[];

    } catch (error) {
        console.error("[FETCH] Falha na consulta:", error);
        return [];
    }
}
