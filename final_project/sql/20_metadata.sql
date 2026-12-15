INSERT INTO Indicator VALUES
    ('quantity', NULL, 1, 100),
    ('decision_reason', NULL, NULL, NULL),
    ('decision_note', '^.{0,450}$', NULL, NULL),
    ('library_id', NULL, 1, NULL),
    ('title_id', NULL, 1, NULL);

INSERT INTO IndicatorValue VALUES
    ('decision_reason','COLLECTION','Fits the collection',1),
    ('decision_reason','SPACE','Limited shelf space',2),
    ('decision_reason','CONDITION','Copy condition',3),
    ('decision_reason','DUPLICATE','Already stocked',4),
    ('decision_reason','OTHER','Other',5);

INSERT INTO DonationTransition VALUES
    ('NEW','SUBMIT','SUBMITTED','DONOR','Submit donation','OFFER'),
    ('SUBMITTED','ACCEPT','ACCEPTED','DIRECTOR','Accept all','ALL'),
    ('SUBMITTED','ACCEPT_PARTIAL','PARTIALLY_ACCEPTED','DIRECTOR','Accept some','BETWEEN'),
    ('SUBMITTED','REJECT','REJECTED','DIRECTOR','Reject donation','ZERO');

INSERT INTO TransitionField VALUES
    ('NEW','SUBMIT','library','Receiving library ID','integer','library_id',1,1),
    ('NEW','SUBMIT','title','Book title ID','integer','title_id',1,2),
    ('NEW','SUBMIT','quantity','Offered copies','integer','quantity',1,3);

INSERT INTO TransitionField (FromState,ActionCode,FieldCode,Label,FieldType,IndicatorCode,RequiredField,DisplayOrder)
SELECT FromState,ActionCode,'reason','Decision reason','select','decision_reason',1,2
FROM DonationTransition WHERE FromState='SUBMITTED'
UNION ALL
SELECT FromState,ActionCode,'note','Additional details','text','decision_note',0,3
FROM DonationTransition WHERE FromState='SUBMITTED'
UNION ALL
SELECT FromState,ActionCode,'quantity','Copies to accept','integer','quantity',1,1
FROM DonationTransition WHERE QuantityRule='BETWEEN';
