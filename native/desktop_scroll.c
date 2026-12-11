/* Smooth mouse-wheel input before it reaches Flutter's GTK view. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <dlfcn.h>
#include <gtk/gtk.h>
#include <math.h>

#define FIRST_STEP_US 8000
#define MAX_STEP_US 18000
#define TARGET_TOLERANCE 12
#define RESPONSE 34.0
#define FINISH_DISTANCE 0.003
#define BASE_SPEED 20.0
#define BACKLOG_GAIN 8.0
#define MAX_ACCELERATION 950.0

typedef struct {
    double distance;
    double velocity;
} Axis;

typedef struct {
    GdkEvent *event;
    guint tick;
    guint32 event_time;
    gint64 received_at;
    gint64 last_frame;
    Axis x;
    Axis y;
} Wheel;

static void clear_wheel(Wheel *wheel) {
    g_clear_pointer(&wheel->event, gdk_event_free);
    wheel->x = wheel->y = (Axis){0, 0};
    wheel->last_frame = 0;
}

static void stop_wheel(GtkWidget *widget, Wheel *wheel) {
    if (wheel->tick) {
        gtk_widget_remove_tick_callback(widget, wheel->tick);
        wheel->tick = 0;
    }
    clear_wheel(wheel);
}

static void free_wheel(gpointer data) {
    Wheel *wheel = data;
    clear_wheel(wheel);
    g_free(wheel);
}

static double advance_axis(Axis *axis, double seconds, double decay) {
    double distance = axis->distance;
    if (distance == 0) {
        axis->velocity = 0;
        return 0;
    }
    if (distance * axis->velocity < 0)
        axis->velocity = 0;

    /* A critically damped spring preserves speed between same-direction detents. */
    double acceleration_term = RESPONSE * distance - axis->velocity;
    double next = (distance + acceleration_term * seconds) * decay;
    double step = distance - next;
    double velocity = (axis->velocity + RESPONSE * acceleration_term * seconds) * decay;

    /* Let fast spins clear more travel with a gradually rising speed limit. */
    double backlog = MAX(0.0, fabs(distance) - 4.0);
    double speed = BASE_SPEED + BACKLOG_GAIN * (sqrt(1.0 + backlog) - 1.0);
    double start_speed = MIN(speed, fabs(axis->velocity));
    double ramp = MIN(seconds, (speed - start_speed) / MAX_ACCELERATION);
    /* Integrate the capped acceleration before any time spent at the speed limit. */
    double max_step = (start_speed + 0.5 * MAX_ACCELERATION * ramp) * ramp + speed * (seconds - ramp);
    if (fabs(step) > max_step) {
        step = copysign(max_step, distance);
        velocity = copysign(start_speed + MAX_ACCELERATION * ramp, distance);
    }
    if (fabs(distance) - fabs(step) <= FINISH_DISTANCE) {
        *axis = (Axis){0, 0};
        return distance;
    }
    axis->distance -= step;
    axis->velocity = velocity;
    return step;
}

static gboolean tick_wheel(GtkWidget *widget, GdkFrameClock *clock, gpointer data) {
    Wheel *wheel = data;
    gint64 frame = gdk_frame_clock_get_frame_time(clock);
    gint64 previous = wheel->last_frame ? wheel->last_frame : wheel->received_at;
    gint64 minimum = wheel->last_frame ? 1 : FIRST_STEP_US;
    /* Keep skipped frames from turning the remaining distance into a jump. */
    gint64 elapsed = CLAMP(frame - previous, minimum, MAX_STEP_US);
    wheel->last_frame = frame;

    double seconds = elapsed / (double)G_USEC_PER_SEC;
    double decay = exp(-RESPONSE * seconds);
    wheel->event->scroll.delta_x = advance_axis(&wheel->x, seconds, decay);
    wheel->event->scroll.delta_y = advance_axis(&wheel->y, seconds, decay);
    wheel->event->scroll.time = wheel->event_time +
        (guint32)(MAX(0, frame - wheel->received_at) / 1000);

    /* Flutter's existing wheel handler still chooses the viewport and bounds. */
    gboolean handled;
    g_signal_emit_by_name(widget, "scroll-event", wheel->event, &handled);
    if (wheel->x.distance != 0 || wheel->y.distance != 0)
        return G_SOURCE_CONTINUE;
    wheel->tick = 0;
    clear_wheel(wheel);
    return G_SOURCE_REMOVE;
}

static gboolean wheel_delta(GdkEvent *event, double *x, double *y) {
    GdkDevice *device = gdk_event_get_source_device(event);
    if (device && gdk_device_get_source(device) != GDK_SOURCE_MOUSE)
        return FALSE;
    switch (event->scroll.direction) {
        case GDK_SCROLL_UP: *y = -1; return TRUE;
        case GDK_SCROLL_DOWN: *y = 1; return TRUE;
        case GDK_SCROLL_LEFT: *x = -1; return TRUE;
        case GDK_SCROLL_RIGHT: *x = 1; return TRUE;
        case GDK_SCROLL_SMOOTH:
            /* High-resolution wheels deliver fractional deltas on XInput. */
            return device && gdk_event_get_scroll_deltas(event, x, y) && (*x != 0 || *y != 0);
    }
    return FALSE;
}

static gboolean handle_event(GtkWidget *widget, GdkEvent *event, gpointer data) {
    Wheel *wheel = data;
    if (event->type != GDK_SCROLL) {
        if (event->type == GDK_BUTTON_PRESS || event->type == GDK_TOUCH_BEGIN ||
            event->type == GDK_LEAVE_NOTIFY ||
            (event->type == GDK_MOTION_NOTIFY && wheel->event &&
             (fabs(event->motion.x - wheel->event->scroll.x) > TARGET_TOLERANCE ||
              fabs(event->motion.y - wheel->event->scroll.y) > TARGET_TOLERANCE)))
            stop_wheel(widget, wheel);
        return FALSE;
    }

    if (gdk_event_is_scroll_stop_event(event))
        return FALSE;

    double x = 0, y = 0;
    gboolean animations = TRUE;
    g_object_get(gtk_widget_get_settings(widget), "gtk-enable-animations", &animations, NULL);
    if (!animations || !gtk_widget_get_frame_clock(widget) ||
        (event->scroll.state & (GDK_SHIFT_MASK | GDK_CONTROL_MASK | GDK_MOD1_MASK |
                                GDK_SUPER_MASK | GDK_META_MASK)) ||
        !wheel_delta(event, &x, &y)) {
        stop_wheel(widget, wheel);
        return FALSE;
    }

    if (wheel->event &&
        (wheel->event->scroll.window != event->scroll.window ||
         gdk_event_get_source_device(wheel->event) != gdk_event_get_source_device(event) ||
         fabs(wheel->event->scroll.x - event->scroll.x) > TARGET_TOLERANCE ||
         fabs(wheel->event->scroll.y - event->scroll.y) > TARGET_TOLERANCE))
        stop_wheel(widget, wheel);

    /* Opposite detents cancel pending travel on the same axis. */
    wheel->x.distance += x;
    wheel->y.distance += y;
    if (wheel->x.distance == 0 && wheel->y.distance == 0) {
        stop_wheel(widget, wheel);
        return TRUE;
    }
    wheel->event_time = event->scroll.time;
    wheel->received_at = g_get_monotonic_time();
    g_clear_pointer(&wheel->event, gdk_event_free);
    wheel->event = gdk_event_copy(event);
    wheel->event->scroll.direction = GDK_SCROLL_SMOOTH;
    if (!wheel->tick)
        wheel->tick = gtk_widget_add_tick_callback(widget, tick_wheel, wheel, NULL);
    return TRUE;
}

static void attach_wheel(GtkWidget *child, gpointer unused) {
    (void)unused;
    if (!GTK_IS_EVENT_BOX(child) || !(gtk_widget_get_events(child) & GDK_SCROLL_MASK))
        return;
    Wheel *wheel = g_new0(Wheel, 1);
    g_object_set_data_full(G_OBJECT(child), "cubeon-wheel", wheel, free_wheel);
    g_signal_connect(child, "event", G_CALLBACK(handle_event), wheel);
    g_signal_connect(child, "unmap", G_CALLBACK(stop_wheel), wheel);
}

typedef struct _FlView FlView;
typedef struct _FlDartProject FlDartProject;

/* Restore the caller's preload list before Flet can start other programs. */
__attribute__((constructor))
static void restore_preload(void) {
    const char *original = g_getenv("CUBEON_WHEEL_PRELOAD_ORIGINAL");
    if (original == NULL)
        return;
    if (*original)
        g_setenv("LD_PRELOAD", original, TRUE);
    else
        g_unsetenv("LD_PRELOAD");
    g_unsetenv("CUBEON_WHEEL_PRELOAD_ORIGINAL");
}

/* Cubeon loads this only in the Flet GTK process. Attach to Flutter's input
 * widget before the window is shown and use GTK's public event/frame APIs. */
__attribute__((visibility("default")))
FlView *fl_view_new(FlDartProject *project) {
    FlView *(*create_view)(FlDartProject *) = dlsym(RTLD_NEXT, "fl_view_new");
    g_return_val_if_fail(create_view != NULL, NULL);
    FlView *view = create_view(project);
    if (view != NULL && GTK_IS_CONTAINER(view))
        gtk_container_foreach(GTK_CONTAINER(view), attach_wheel, NULL);
    return view;
}
