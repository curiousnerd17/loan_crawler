import argparse
import sys
import asyncio
import logging
import signal

from crawler.scrapy_settings import SCRAPY_SETTINGS

# Ensure Windows uses the selector event loop for Twisted asyncio reactor compatibility
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

# Install the asyncio reactor early, before Scrapy/Twisted reactor is imported elsewhere
try:
    if SCRAPY_SETTINGS.get("TWISTED_REACTOR") == "twisted.internet.asyncioreactor.AsyncioSelectorReactor":
        from twisted.internet import asyncioreactor

        try:
            asyncioreactor.install()
        except Exception:
            # Reactor may already be installed; ignore installation errors here
            pass
except Exception:
    pass

from crawler.config import all_start_urls

logger = logging.getLogger(__name__)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the loan document crawler.")
    parser.add_argument("--start-url", help="Crawl a single institution or disclosure URL.")
    parser.add_argument("--category", help="Crawl only one registry category.")
    parser.add_argument("--max-pages", type=int, default=250, help="Maximum pages per start URL.")
    return parser.parse_args(argv)


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-5.5s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def install_shutdown_handlers(process) -> None:
    def _shutdown_handler(signum, frame):
        logger.info("Received signal %s, initiating graceful shutdown...", signum)
        try:
            process.stop()
        except Exception:
            logger.exception("Failed to stop crawler process cleanly")

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)


def main():
    configure_logging()
    args = parse_args()

    from scrapy.crawler import CrawlerProcess
    from crawler.spiders.bank_spider import BankSpider

    process = CrawlerProcess(settings=SCRAPY_SETTINGS)
    install_shutdown_handlers(process)

    start_urls = [args.start_url] if args.start_url else all_start_urls(category=args.category)
    for start_url in start_urls:
        process.crawl(BankSpider, start_url=start_url, max_pages=args.max_pages)

    process.start()


if __name__ == "__main__":
    main()
