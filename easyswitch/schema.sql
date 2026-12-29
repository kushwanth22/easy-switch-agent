-- Everything the old design kept in a graph fits in seven small tables.
CREATE TABLE plans (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, family TEXT NOT NULL, hotspot_gb INTEGER NOT NULL
);
CREATE TABLE plan_prices (
    plan_id TEXT NOT NULL REFERENCES plans(id), lines INTEGER NOT NULL,
    monthly_cents INTEGER NOT NULL,     -- includes taxes and fees, like the bill total
    PRIMARY KEY (plan_id, lines)
);
CREATE TABLE promos (
    id TEXT PRIMARY KEY, name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('monthly_credit', 'one_time', 'device_payoff')),
    amount_cents INTEGER NOT NULL, months INTEGER NOT NULL,
    min_lines INTEGER NOT NULL, stack_group TEXT NOT NULL,       -- one promo per group
    device_rule TEXT NOT NULL CHECK (device_rule IN ('any', 'paid_off', 'financed')),
    expires_on TEXT NOT NULL,
    condition TEXT                      -- what the customer must do, shown with the quote
);
-- These two were graph edges: promo -> plan family, promo -> device.
CREATE TABLE promo_families (promo_id TEXT REFERENCES promos(id), family TEXT, PRIMARY KEY (promo_id, family));
CREATE TABLE promo_devices  (promo_id TEXT REFERENCES promos(id), device TEXT, PRIMARY KEY (promo_id, device));
-- This was the "equivalence" edge: competitor plan -> our plan family.
CREATE TABLE competitor_plans (
    carrier TEXT, name TEXT, hotspot_gb INTEGER, similar_family TEXT, PRIMARY KEY (carrier, name)
);

INSERT INTO plans VALUES
    ('ESSENTIALS', 'Essentials', 'essentials', 5),
    ('PLUS', 'Plus', 'plus', 50),
    ('MAX', 'Max', 'max', 200);
INSERT INTO plan_prices VALUES
    ('ESSENTIALS',1,5000),('ESSENTIALS',2,8000),('ESSENTIALS',3,9000),('ESSENTIALS',4,10000),
    ('PLUS',1,7000),('PLUS',2,12000),('PLUS',3,14000),('PLUS',4,15500),
    ('MAX',1,8500),('MAX',2,15000),('MAX',3,18000),('MAX',4,20000);
INSERT INTO promos VALUES
    ('SWITCH10','$10 monthly switcher credit','monthly_credit',1000,12,1,'monthly','any','2099-12-31',NULL),
    ('FAMILY20','$20 monthly family credit','monthly_credit',2000,24,3,'monthly','any','2099-12-31',NULL),
    ('OLD50','Expired $50 monthly credit','monthly_credit',5000,12,1,'monthly','any','2025-12-31',NULL),
    ('TRADEIN200','$200 trade-in credit','one_time',20000,0,1,'device','paid_off','2099-12-31','The $200 credit requires trading in an eligible phone.'),
    ('PAYOFF500','Device payoff up to $500','device_payoff',50000,0,1,'device','financed','2099-12-31',NULL);
INSERT INTO promo_families VALUES
    ('SWITCH10','essentials'),('SWITCH10','plus'),('FAMILY20','plus'),('FAMILY20','max'),
    ('OLD50','essentials'),('OLD50','plus'),('OLD50','max'),
    ('TRADEIN200','plus'),('TRADEIN200','max'),
    ('PAYOFF500','essentials'),('PAYOFF500','plus'),('PAYOFF500','max');
INSERT INTO promo_devices VALUES ('TRADEIN200','nova'),('TRADEIN200','aurora');
INSERT INTO competitor_plans VALUES
    ('Summit Wireless','Unlimited Pro',40,'plus'),
    ('Summit Wireless','Unlimited Start',5,'essentials'),
    ('BlueLine Cellular','Blue Max',50,'plus'),
    ('BlueLine Cellular','Blue Basic',0,'essentials');
