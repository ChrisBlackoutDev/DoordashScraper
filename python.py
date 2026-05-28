import scraper


if __name__ == "__main__":
    scraper.configure_from_args(scraper.parse_args())
    scraper.uc.loop().run_until_complete(scraper.main())
