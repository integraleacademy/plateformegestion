def post_worker_init(worker):
    # Start after the fork, including when Gunicorn preloads the Flask app.
    import app as services
    from services import finance_sources, published_schedule_import
    published_schedule_import.start(services)
    services.jury_workflow.start(services.app, services)
    finance_sources.warm_up()
    from services.cockpit import sources as cockpit_sources
    cockpit_sources.warm_up(services)
