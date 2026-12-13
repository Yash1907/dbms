CREATE TABLE IF NOT EXISTS SourceIdentity (
    SingletonID TINYINT PRIMARY KEY CHECK (SingletonID=1),
    SourceID CHAR(36) NOT NULL UNIQUE
);
INSERT IGNORE INTO SourceIdentity VALUES (1, UUID());

CREATE TABLE IF NOT EXISTS DonationRequest (
    PersonID BIGINT UNSIGNED NOT NULL,
    RequestKey CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PayloadSHA CHAR(64) NOT NULL,
    DonationID BIGINT UNSIGNED NULL UNIQUE,
    PRIMARY KEY (PersonID, RequestKey),
    FOREIGN KEY (PersonID) REFERENCES UserAccount(UserID),
    FOREIGN KEY (DonationID) REFERENCES Donation(DonationID)
);

CREATE OR REPLACE DEFINER='koha_final_definer'@'localhost' VIEW final_rejected_attempts AS
SELECT AttemptID,DonationID,RecordedAt,DatabaseLogin,SystemID,PersonID,ActionCode,ErrorNumber,Reason
FROM RejectedOperation
WHERE EXISTS (SELECT 1 FROM SessionIdentity s JOIN UserAccount u ON u.UserID=s.PersonID AND u.IsActive
              JOIN UserRole r ON r.UserID=s.PersonID AND r.RoleCode='AUDITOR'
              WHERE s.LoginName=SUBSTRING_INDEX(USER(),'@',1));

CREATE OR REPLACE DEFINER='koha_final_definer'@'localhost' VIEW final_active_loans AS
SELECT l.LoanID,t.Title,c.BookCopyID,l.CheckoutLibraryID,l.CheckoutAt
FROM Loan l JOIN BookCopy c USING (BookCopyID) JOIN BookTitle t USING (BookTitleID)
WHERE l.PatronUserID=final_person() AND l.LoanStatus='ACTIVE';

CREATE OR REPLACE DEFINER='koha_final_definer'@'localhost' VIEW final_loanable_copies AS
SELECT c.BookCopyID,c.CurrentLibraryID,t.Title,l.LibraryName
FROM BookCopy c JOIN BookTitle t USING (BookTitleID)
JOIN Library l ON l.LibraryID=c.CurrentLibraryID AND l.LibraryStatus='ACTIVE'
WHERE c.CopyStatus='AVAILABLE';

CREATE OR REPLACE DEFINER='koha_final_definer'@'localhost' VIEW final_active_libraries AS
SELECT LibraryID,LibraryName FROM Library WHERE LibraryStatus='ACTIVE';

CREATE OR REPLACE VIEW final_donation_violations AS
SELECT d.DonationID
FROM Donation d LEFT JOIN DonationItem i USING (DonationID) LEFT JOIN DonationReceipt r USING (DonationID)
LEFT JOIN (SELECT DonationItemID,COUNT(*) AS Copies FROM BookCopy WHERE DonationItemID IS NOT NULL GROUP BY DonationItemID) c
  ON c.DonationItemID=i.DonationItemID
WHERE i.DonationItemID IS NULL OR COALESCE(c.Copies,0)<>COALESCE(i.AcceptedQuantity,0)
   OR (d.DonationStatus='SUBMITTED' AND (i.AcceptedQuantity IS NOT NULL OR r.DonationID IS NOT NULL))
   OR (d.DonationStatus<>'SUBMITTED' AND (i.AcceptedQuantity IS NULL OR r.DonationID IS NULL))
   OR (d.DonationStatus='ACCEPTED' AND i.AcceptedQuantity<>i.OfferedQuantity)
   OR (d.DonationStatus='PARTIALLY_ACCEPTED' AND (i.AcceptedQuantity<1 OR i.AcceptedQuantity>=i.OfferedQuantity))
   OR (d.DonationStatus='REJECTED' AND i.AcceptedQuantity<>0);

DROP PROCEDURE IF EXISTS sp_SubmitDonation;
DROP PROCEDURE IF EXISTS sp_AcceptDonation;
DROP PROCEDURE IF EXISTS sp_RejectDonation;
