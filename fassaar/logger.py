from .config import Config
import logging
import traceback

eqs = {
    'ERROR': 40,
    'WARNING': 30,
    'INFO': 20,
    'DEBUG': 10,
    'NOTSET': 0,
}

logger = logging.getLogger(__name__)
logger.setLevel(eqs[Config.General['log_level']])

# Create formatters and add it to handlers
log_file = Config.getAppDataPath('app.log')
with open(log_file, 'wb') as lf:
    if Config.General['flush_log']:
        lf.flush()

log_handler = logging.FileHandler(log_file)
# stream_handler = logging.StreamHandler()
log_handler.setFormatter(logging.Formatter("%(asctime)s - [%(levelname)s] : %(message)s"))
# stream_handler.setFormatter(logging.Formatter("%(asctime)s - [%(levelname)s] : %(message)s"))

# Add handlers to the logger
logger.addHandler(log_handler)
# logger.addHandler(stream_handler)



def LOG_ERROR_EXCEPTION(e, tb):
    """
    Displays an advanced traceback of the exception
    :param e: exception
    :param tb: traceback for the exception
    """
    logger.error(''.join(traceback.format_tb(tb)) + repr(e))


def LOG_ERROR(*msgs):
    logger.error(' '.join(map(str, msgs)).encode('utf-8', errors='replace'))


def LOG_WARNING(*msgs):
    logger.warning(' '.join(map(str, msgs)).encode('utf-8', errors='replace'))


def LOG_INFO(*msgs):
    logger.info(' '.join(map(str, msgs)).encode('utf-8', errors='replace'))


def LOG_DEBUG(*msgs):
    logger.debug(' '.join(map(str, msgs)).encode('utf-8', errors='replace'))
