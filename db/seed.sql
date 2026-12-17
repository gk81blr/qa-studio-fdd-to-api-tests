-- Reference data. SOC codes are real BLS codes; TTOC numbers are illustrative.

INSERT OR REPLACE INTO soc VALUES
 ('35-3031', 'Waiters and Waitresses', 1),
 ('35-3011', 'Bartenders', 1),
 ('39-5012', 'Hairdressers, Hairstylists, and Cosmetologists', 1),
 ('35-2014', 'Cooks, Restaurant', 0),
 ('13-2011', 'Accountants and Auditors', 0),
 ('43-3051', 'Payroll and Timekeeping Clerks', 0);

INSERT OR REPLACE INTO ttoc VALUES
 ('101', 'Bartenders'),
 ('102', 'Wait staff'),
 ('201', 'Hairstylists and cosmetologists');

INSERT OR REPLACE INTO soc_ttoc VALUES
 ('35-3031', '102'),
 ('35-3011', '101'),
 ('39-5012', '201');

INSERT OR REPLACE INTO client VALUES
 ('ACME',  'Acme Restaurants'),
 ('BETA',  'Beta Hospitality'),
 ('GAMMA', 'Gamma Accounting');

INSERT OR REPLACE INTO client_feature VALUES
 ('ACME',  'TIPS_REPORTING', 1, '2026-01-01'),
 ('BETA',  'TIPS_REPORTING', 1, '2026-01-15'),
 ('GAMMA', 'TIPS_REPORTING', 0, NULL);
