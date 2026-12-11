-- Query run by fetch_pdl.py against People Data Labs' free company dataset in Snowflake.
-- The result is saved, unchanged, to datasources/pdl/companies.csv.
--
-- Fill in the table name: in Snowsight, open Data Products -> Marketplace (or Data -> Databases) and copy the
-- fully qualified name of the PDL company table. Check the column names with DESCRIBE TABLE <table>; the ones
-- below are those of the free company dataset as documented by PDL and may differ in your copy.

SELECT
    id,
    name,
    website,
    linkedin_url,
    industry,
    size,
    founded,
    country
FROM FREECOMPANYDATASET
WHERE LOWER(country) IN ('denmark', 'france', 'germany', 'ireland', 'italy',
                         'norway', 'poland', 'sweden', 'switzerland', 'united kingdom')
  AND size IN ('1-10', '11-50')
  AND linkedin_url IS NOT NULL
  AND industry IS NOT NULL
  AND founded >= YEAR(CURRENT_DATE()) - 2
QUALIFY ROW_NUMBER() OVER (PARTITION BY country ORDER BY founded DESC, name) <= 10
ORDER BY country, name
