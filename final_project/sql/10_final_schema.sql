ALTER TABLE Donation
    MODIFY DonationStatus ENUM('SUBMITTED','ACCEPTED','PARTIALLY_ACCEPTED','REJECTED') NOT NULL DEFAULT 'SUBMITTED',
    DROP CHECK chk_donation_decision,
    ADD CONSTRAINT chk_final_donation_decision CHECK (
        (DonationStatus = 'SUBMITTED' AND DecidedAt IS NULL AND DecidedByUserID IS NULL AND DecisionNote IS NULL)
        OR (DonationStatus <> 'SUBMITTED' AND DecidedAt IS NOT NULL AND DecidedByUserID IS NOT NULL
            AND DecisionNote IS NOT NULL AND CHAR_LENGTH(TRIM(DecisionNote)) > 0)
    ),
    ADD INDEX ix_donation_daily (SubmittedAt, DonationID),
    ADD INDEX ix_decision_daily (DecidedAt, DonationID);

ALTER TABLE DonationItem ADD CONSTRAINT uq_final_donation_single_title UNIQUE (DonationID);
ALTER TABLE Loan ADD INDEX ix_checkout_daily (CheckoutAt, LoanID),
    ADD INDEX ix_return_daily (ReturnedAt, LoanID);

CREATE TABLE DonationReceipt (
    DonationID BIGINT UNSIGNED PRIMARY KEY,
    IssuedAt DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    CONSTRAINT fk_receipt_owner FOREIGN KEY (DonationID) REFERENCES Donation(DonationID)
);

CREATE TABLE SessionIdentity (
    LoginName VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    SystemID VARCHAR(32) NOT NULL,
    PersonID BIGINT UNSIGNED NULL,
    FOREIGN KEY (PersonID) REFERENCES UserAccount(UserID)
);

CREATE TABLE Indicator (
    IndicatorCode VARCHAR(40) PRIMARY KEY,
    MatchPattern VARCHAR(255) NULL,
    MinInteger INT NULL,
    MaxInteger INT NULL
);

CREATE TABLE IndicatorValue (
    IndicatorCode VARCHAR(40) NOT NULL,
    ValueCode VARCHAR(40) NOT NULL,
    Label VARCHAR(80) NOT NULL,
    DisplayOrder INT NOT NULL,
    PRIMARY KEY (IndicatorCode, ValueCode),
    FOREIGN KEY (IndicatorCode) REFERENCES Indicator(IndicatorCode)
);

CREATE TABLE DonationTransition (
    FromState VARCHAR(24) NOT NULL,
    ActionCode VARCHAR(24) NOT NULL,
    ToState VARCHAR(24) NOT NULL,
    RoleCode VARCHAR(20) NOT NULL,
    ActionLabel VARCHAR(80) NOT NULL,
    QuantityRule ENUM('OFFER','ALL','BETWEEN','ZERO') NOT NULL,
    PRIMARY KEY (FromState, ActionCode),
    FOREIGN KEY (RoleCode) REFERENCES BusinessRole(RoleCode)
);

CREATE TABLE TransitionField (
    FromState VARCHAR(24) NOT NULL,
    ActionCode VARCHAR(24) NOT NULL,
    FieldCode VARCHAR(24) NOT NULL,
    Label VARCHAR(80) NOT NULL,
    FieldType ENUM('integer','text','select') NOT NULL,
    IndicatorCode VARCHAR(40) NULL,
    RequiredField BOOLEAN NOT NULL,
    DisplayOrder INT NOT NULL,
    PRIMARY KEY (FromState, ActionCode, FieldCode),
    FOREIGN KEY (FromState, ActionCode) REFERENCES DonationTransition(FromState, ActionCode),
    FOREIGN KEY (IndicatorCode) REFERENCES Indicator(IndicatorCode)
);

CREATE TABLE RejectedOperation (
    AttemptID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    DonationID BIGINT UNSIGNED NULL,
    RecordedAt DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    DatabaseLogin VARCHAR(288) NOT NULL,
    SystemID VARCHAR(32) NULL,
    PersonID BIGINT UNSIGNED NULL,
    ActionCode VARCHAR(80) NOT NULL,
    ErrorNumber INT NOT NULL,
    Reason VARCHAR(512) NOT NULL,
    BeforeData JSON NULL,
    RequestedData JSON NOT NULL,
    INDEX ix_attempt_history (DonationID, RecordedAt, AttemptID)
);

CREATE TABLE ChangeSequence (
    SingletonID TINYINT PRIMARY KEY CHECK (SingletonID = 1),
    LastID BIGINT UNSIGNED NOT NULL
);
INSERT INTO ChangeSequence VALUES (1, 0);

CREATE TABLE WarehouseChange (
    ChangeID BIGINT UNSIGNED PRIMARY KEY,
    EventAt DATETIME(6) NOT NULL,
    LibraryID BIGINT UNSIGNED NOT NULL,
    EventType VARCHAR(24) NOT NULL,
    EntityID BIGINT UNSIGNED NOT NULL,
    Quantity INT NOT NULL DEFAULT 1
);
