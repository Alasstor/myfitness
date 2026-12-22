package com.alasstor.myfitness;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import java.time.LocalDate;
import java.time.ZoneId;

/**
 * Aviso de parón: una notificación a los 5 y a los 10 días de la última actividad, aunque no se
 * abra la app. Cada vez que la app carga datos, la página manda el día de la última actividad y
 * el aviso se vuelve a programar desde ahí.
 */
public class AvisoParon extends BroadcastReceiver {
    private static final String CHANNEL = "constancia";
    private static final String PREFS = "constancia";
    private static final int ID = 3;
    private static final int HORA = 18;

    static void programar(Context c, String ultima, boolean silencio, int dias1, int dias2) {
        prefs(c).edit().putString("ultima", ultima).putBoolean("silencio", silencio)
                .putInt("dias1", dias1).putInt("dias2", dias2).apply();
        poner(c);
    }

    private static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static void poner(Context c) {
        AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
        PendingIntent pi = PendingIntent.getBroadcast(c, 0, new Intent(c, AvisoParon.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        am.cancel(pi);
        SharedPreferences p = prefs(c);
        String ultima = p.getString("ultima", null);
        if (ultima == null || p.getBoolean("silencio", false)) return;
        long ahora = System.currentTimeMillis();
        for (int d : new int[]{p.getInt("dias1", 5), p.getInt("dias2", 10)}) {
            long t;
            try {
                t = LocalDate.parse(ultima).plusDays(d).atTime(HORA, 0).atZone(ZoneId.systemDefault())
                        .toInstant().toEpochMilli();
            } catch (RuntimeException e) {
                return;
            }
            if (t > ahora) {
                am.set(AlarmManager.RTC_WAKEUP, t, pi);   // hora aproximada: no necesita permisos
                return;
            }
        }
    }

    @Override
    public void onReceive(Context c, Intent intent) {
        // Al reiniciar el móvil se pierden las alarmas: solo hay que volver a ponerla
        if (Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            poner(c);
            return;
        }
        SharedPreferences p = prefs(c);
        String ultima = p.getString("ultima", null);
        if (ultima == null || p.getBoolean("silencio", false)) return;
        long dias;
        try {
            dias = LocalDate.now().toEpochDay() - LocalDate.parse(ultima).toEpochDay();
        } catch (RuntimeException e) {
            return;
        }
        if (dias >= p.getInt("dias1", 5)) avisar(c, dias);
        poner(c);
    }

    private static void avisar(Context c, long dias) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Aviso de parón",
                    NotificationManager.IMPORTANCE_DEFAULT);
            ch.setDescription("Te avisa si llevas varios días sin actividades");
            nm.createNotificationChannel(ch);
        }
        String texto = "Con 20-25 min suaves hoy basta para no perder el hilo. Si has entrenado, abre la app "
                + "y pulsa Actualizar. Si has parado a propósito, díselo ahí.";
        Intent i = new Intent(c, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        nm.notify(ID, new Notification.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle("Llevas " + dias + " días sin actividades")
                .setContentText(texto)
                .setStyle(new Notification.BigTextStyle().bigText(texto))
                .setContentIntent(PendingIntent.getActivity(c, 1, i,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
                .setAutoCancel(true)
                .build());
    }
}
