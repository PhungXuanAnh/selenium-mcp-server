import os

# Chrome's Local Network Access blocks a public page (e.g. a QA site) from loading scripts from
# 127.0.0.1 (e.g. a local dev bundle). "1" launches Chrome with that check off.
DISABLE_LOCAL_NETWORK_ACCESS_CHECKS = (
    os.environ.get("SELENIUM_MCP_DISABLE_LOCAL_NETWORK_ACCESS_CHECKS") == "1"
)


LOGGING_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[%(asctime)s] [%(filename)s:%(lineno)d] %(levelname)s: %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S"
        },
    },
    "handlers": {
        "app.INFO": {
            "level": "INFO",
            "class": "logging.handlers.RotatingFileHandler",
            "formatter": "verbose",
            "filename": "/tmp/selenium-mcp.log",
            "maxBytes": 100000 * 1024,  # 100MB
            "backupCount": 3,
        },
    },
    "loggers": {
        "root": {
            "handlers": ["app.INFO"],
            "propagate": False,
            "level": "INFO",
        },
        # "selenium": {
        #     "handlers": ["app.DEBUG"],
        #     "propagate": False,
        #     "level": "DEBUG",
        # },
    },
}
