import os


def post_worker_init(worker):
    # Start after the fork, including when Gunicorn preloads the Flask app.
    import app as services
    from services import a3p_fees
    if os.environ.get("RENDER_SERVICE_ID") and not services.app.testing:
        a3p_fees.start_alerts(services.app)
    from services import published_schedule_import
    published_schedule_import.start(services)
    services.jury_workflow.start(services.app, services)
    from services import edof_daily, edof_sessions
    edof_daily.start(services.app, services, edof_sessions)
    from services.cockpit import sources as cockpit_sources
    cockpit_sources.warm_up(services)
