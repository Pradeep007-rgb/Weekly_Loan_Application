-- WeeklyLoan production schema (MySQL 8.0+).
-- PasswordHash values must be generated server-side with Werkzeug/Argon2; never store plaintext passwords.
CREATE DATABASE IF NOT EXISTS WeeklyLoan
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE WeeklyLoan;

CREATE TABLE Admin (
  AdminID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  FullName VARCHAR(120) NOT NULL,
  Email VARCHAR(160) NOT NULL UNIQUE,
  PasswordHash VARCHAR(255) NOT NULL,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UpdatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE Staff (
  StaffID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  FullName VARCHAR(120) NOT NULL,
  Email VARCHAR(160) NOT NULL UNIQUE,
  PasswordHash VARCHAR(255) NOT NULL,
  Mobile VARCHAR(16) NOT NULL UNIQUE,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UpdatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE Customers (
  CustomerID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  CustomerCode VARCHAR(24) NOT NULL UNIQUE,
  FullName VARCHAR(120) NOT NULL,
  Mobile VARCHAR(16) NOT NULL UNIQUE,
  Address VARCHAR(500) NOT NULL,
  Email VARCHAR(160) NULL,
  RegistrationDate DATE NOT NULL,
  CustomerStatus ENUM('Active','Inactive') NOT NULL DEFAULT 'Active',
  AssignedStaffID BIGINT UNSIGNED NULL,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UpdatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_customers_staff FOREIGN KEY (AssignedStaffID) REFERENCES Staff(StaffID)
    ON UPDATE CASCADE ON DELETE SET NULL,
  INDEX idx_customers_name (FullName),
  INDEX idx_customers_status (CustomerStatus)
) ENGINE=InnoDB;

CREATE TABLE Loans (
  LoanID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  LoanCode VARCHAR(24) NOT NULL UNIQUE,
  CustomerID BIGINT UNSIGNED NOT NULL,
  PrincipalAmount DECIMAL(12,2) NOT NULL,
  InterestCharges DECIMAL(12,2) NOT NULL DEFAULT 0,
  NumberOfWeeks SMALLINT UNSIGNED NOT NULL,
  WeeklyInstallment DECIMAL(12,2) NOT NULL,
  LoanStartDate DATE NOT NULL,
  LoanEndDate DATE NOT NULL,
  TotalRepayment DECIMAL(12,2) NOT NULL,
  LoanStatus ENUM('Active','Completed','Defaulted','Closed') NOT NULL DEFAULT 'Active',
  LateChargeAmount DECIMAL(10,2) NOT NULL DEFAULT 0,
  LateChargeDisclosed BOOLEAN NOT NULL DEFAULT FALSE,
  CreatedByAdminID BIGINT UNSIGNED NULL,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_loans_customer FOREIGN KEY (CustomerID) REFERENCES Customers(CustomerID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT fk_loans_admin FOREIGN KEY (CreatedByAdminID) REFERENCES Admin(AdminID)
    ON UPDATE CASCADE ON DELETE SET NULL,
  CONSTRAINT chk_loan_amounts CHECK (PrincipalAmount > 0 AND InterestCharges >= 0 AND TotalRepayment > 0),
  CONSTRAINT chk_loan_weeks CHECK (NumberOfWeeks = 10),
  CONSTRAINT chk_late_charge_disclosure CHECK (LateChargeAmount = 0 OR LateChargeDisclosed = TRUE),
  INDEX idx_loans_customer_status (CustomerID, LoanStatus),
  INDEX idx_loans_dates (LoanStartDate, LoanEndDate)
) ENGINE=InnoDB;

CREATE TABLE Installments (
  InstallmentID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  LoanID BIGINT UNSIGNED NOT NULL,
  InstallmentNumber SMALLINT UNSIGNED NOT NULL,
  DueDate DATE NOT NULL,
  PrincipalDue DECIMAL(12,2) NOT NULL,
  InterestDue DECIMAL(12,2) NOT NULL DEFAULT 0,
  LateCharge DECIMAL(10,2) NOT NULL DEFAULT 0,
  AmountPaid DECIMAL(12,2) NOT NULL DEFAULT 0,
  PrincipalPaid DECIMAL(12,2) NOT NULL DEFAULT 0,
  InterestPaid DECIMAL(12,2) NOT NULL DEFAULT 0,
  AccruedInterestDue DECIMAL(12,2) NOT NULL DEFAULT 0,
  AccruedInterestPaid DECIMAL(12,2) NOT NULL DEFAULT 0,
  AccruedInterestWaived DECIMAL(12,2) NOT NULL DEFAULT 0,
  InterestAccrualWeek SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  InterestAccrualCancelledAt TIMESTAMP NULL,
  InterestAccrualCancelledByAdminID BIGINT UNSIGNED NULL,
  LateChargePaid DECIMAL(10,2) NOT NULL DEFAULT 0,
  PaymentStatus ENUM('Paid','Pending','Partially Paid','Overdue') NOT NULL DEFAULT 'Pending',
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_installments_loan FOREIGN KEY (LoanID) REFERENCES Loans(LoanID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT fk_installments_interest_cancel_admin FOREIGN KEY (InterestAccrualCancelledByAdminID)
    REFERENCES Admin(AdminID) ON UPDATE CASCADE ON DELETE SET NULL,
  CONSTRAINT uq_installment_number UNIQUE (LoanID, InstallmentNumber),
  CONSTRAINT chk_installment_amounts CHECK (
    PrincipalDue >= 0 AND InterestDue >= 0 AND LateCharge >= 0 AND AmountPaid >= 0
    AND AccruedInterestDue >= 0 AND AccruedInterestPaid >= 0 AND AccruedInterestWaived >= 0
  ),
  INDEX idx_installments_due_status (DueDate, PaymentStatus)
) ENGINE=InnoDB;

CREATE TABLE Payments (
  PaymentID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  InstallmentID BIGINT UNSIGNED NOT NULL,
  Amount DECIMAL(12,2) NOT NULL,
  PaymentDate DATE NOT NULL,
  TransactionReference VARCHAR(100) NULL UNIQUE,
  AppliedPrincipal DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedInterest DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedAccruedInterest DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedLateCharge DECIMAL(10,2) NOT NULL DEFAULT 0,
  RecordedByStaffID BIGINT UNSIGNED NULL,
  ReceivedByAdminID BIGINT UNSIGNED NULL,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CorrectedAt TIMESTAMP NULL,
  CONSTRAINT fk_payments_installment FOREIGN KEY (InstallmentID) REFERENCES Installments(InstallmentID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT fk_payments_staff FOREIGN KEY (RecordedByStaffID) REFERENCES Staff(StaffID)
    ON UPDATE CASCADE ON DELETE SET NULL,
  CONSTRAINT fk_payments_admin FOREIGN KEY (ReceivedByAdminID) REFERENCES Admin(AdminID)
    ON UPDATE CASCADE ON DELETE SET NULL,
  CONSTRAINT chk_payment_amount CHECK (Amount > 0),
  INDEX idx_payments_date (PaymentDate)
) ENGINE=InnoDB;

CREATE TABLE PaymentAllocations (
  PaymentID BIGINT UNSIGNED NOT NULL,
  InstallmentID BIGINT UNSIGNED NOT NULL,
  Amount DECIMAL(12,2) NOT NULL,
  AppliedPrincipal DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedInterest DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedAccruedInterest DECIMAL(12,2) NOT NULL DEFAULT 0,
  AppliedLateCharge DECIMAL(10,2) NOT NULL DEFAULT 0,
  PRIMARY KEY (PaymentID, InstallmentID),
  CONSTRAINT fk_payment_allocations_payment FOREIGN KEY (PaymentID) REFERENCES Payments(PaymentID)
    ON UPDATE CASCADE ON DELETE CASCADE,
  CONSTRAINT fk_payment_allocations_installment FOREIGN KEY (InstallmentID) REFERENCES Installments(InstallmentID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT chk_payment_allocation_amount CHECK (Amount > 0),
  INDEX idx_payment_allocations_installment (InstallmentID)
) ENGINE=InnoDB;

CREATE TABLE LoanCharges (
  LoanChargeID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  LoanID BIGINT UNSIGNED NOT NULL,
  InstallmentID BIGINT UNSIGNED NULL,
  ChargeType ENUM('late_fee','other_disclosed') NOT NULL,
  Amount DECIMAL(10,2) NOT NULL,
  Description VARCHAR(255) NOT NULL,
  Disclosed BOOLEAN NOT NULL,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_charges_loan FOREIGN KEY (LoanID) REFERENCES Loans(LoanID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT fk_charges_installment FOREIGN KEY (InstallmentID) REFERENCES Installments(InstallmentID)
    ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT uq_installment_charge UNIQUE (InstallmentID, ChargeType),
  CONSTRAINT chk_charge_amount CHECK (Amount >= 0),
  CONSTRAINT chk_charge_disclosure CHECK (Disclosed = TRUE)
) ENGINE=InnoDB;

CREATE TABLE AuditLogs (
  AuditLogID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  ActorRole ENUM('admin','staff') NOT NULL,
  AdminID BIGINT UNSIGNED NULL,
  StaffID BIGINT UNSIGNED NULL,
  Action VARCHAR(40) NOT NULL,
  EntityType VARCHAR(40) NOT NULL,
  EntityID BIGINT UNSIGNED NULL,
  BeforeData JSON NULL,
  AfterData JSON NULL,
  CreatedAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_audit_admin FOREIGN KEY (AdminID) REFERENCES Admin(AdminID) ON DELETE SET NULL,
  CONSTRAINT fk_audit_staff FOREIGN KEY (StaffID) REFERENCES Staff(StaffID) ON DELETE SET NULL,
  INDEX idx_audit_entity (EntityType, EntityID, CreatedAt),
  INDEX idx_audit_actor (ActorRole, CreatedAt)
) ENGINE=InnoDB;

-- Example staff/admin records. Replace the password hashes with generated hashes before deployment.
INSERT INTO Admin (FullName, Email, PasswordHash) VALUES
('Demo Administrator', 'admin@example.test', 'REPLACE_WITH_SERVER_GENERATED_PASSWORD_HASH');
INSERT INTO Staff (FullName, Email, PasswordHash, Mobile) VALUES
('Demo Staff', 'staff@example.test', 'REPLACE_WITH_SERVER_GENERATED_PASSWORD_HASH', '+919876543210');

-- Sample customer records use reserved example.test addresses and fictional values.
INSERT INTO Customers (CustomerCode,FullName,Mobile,Address,Email,RegistrationDate,CustomerStatus)
VALUES
('WL-C1416001','Asha Sample','+919876540001','12 Example Street, Bengaluru','asha@example.test',CURRENT_DATE,'Active'),
('WL-C1416002','Dev Sample','+919876540002','8 Demo Avenue, Mysuru','dev@example.test',CURRENT_DATE,'Active');

-- Sample loan, schedule, and disclosed-charge configuration.
INSERT INTO Loans
(LoanCode,CustomerID,PrincipalAmount,InterestCharges,NumberOfWeeks,WeeklyInstallment,LoanStartDate,LoanEndDate,
 TotalRepayment,LoanStatus,LateChargeAmount,LateChargeDisclosed,CreatedByAdminID)
SELECT 'WL-L0001',CustomerID,10000.00,0.00,10,1000.00,CURRENT_DATE,
       DATE_ADD(CURRENT_DATE,INTERVAL 70 DAY),10000.00,'Active',100.00,TRUE,
       (SELECT AdminID FROM Admin WHERE Email='admin@example.test')
FROM Customers WHERE CustomerCode='WL-C1416001';

DELIMITER //
CREATE PROCEDURE SeedWeeklyLoanSchedule(IN p_loan_code VARCHAR(24))
BEGIN
  DECLARE v_loan_id BIGINT UNSIGNED;
  DECLARE v_principal DECIMAL(12,2);
  DECLARE v_interest DECIMAL(12,2);
  DECLARE v_weeks INT;
  DECLARE v_start DATE;
  DECLARE v_n INT DEFAULT 1;
  DECLARE v_principal_part DECIMAL(12,2);
  DECLARE v_interest_part DECIMAL(12,2);
  SELECT LoanID,PrincipalAmount,InterestCharges,NumberOfWeeks,LoanStartDate
    INTO v_loan_id,v_principal,v_interest,v_weeks,v_start FROM Loans WHERE LoanCode=p_loan_code;
  WHILE v_n <= v_weeks DO
    SET v_principal_part = IF(v_n < v_weeks, ROUND(v_principal/v_weeks,2), v_principal-ROUND(v_principal/v_weeks,2)*(v_weeks-1));
    SET v_interest_part = IF(v_n < v_weeks, ROUND(v_interest/v_weeks,2), v_interest-ROUND(v_interest/v_weeks,2)*(v_weeks-1));
    INSERT INTO Installments(LoanID,InstallmentNumber,DueDate,PrincipalDue,InterestDue)
      VALUES(v_loan_id,v_n,DATE_ADD(v_start,INTERVAL (7*v_n) DAY),v_principal_part,v_interest_part);
    SET v_n=v_n+1;
  END WHILE;
END//
DELIMITER ;
CALL SeedWeeklyLoanSchedule('WL-L0001');
DROP PROCEDURE SeedWeeklyLoanSchedule;

INSERT INTO Payments
(InstallmentID,Amount,PaymentDate,TransactionReference,AppliedPrincipal,AppliedInterest,ReceivedByAdminID)
SELECT i.InstallmentID,i.PrincipalDue+i.InterestDue,CURRENT_DATE,'WL-DEMO-REC-0001',
       i.PrincipalDue,i.InterestDue,(SELECT AdminID FROM Admin WHERE Email='admin@example.test')
FROM Installments i
JOIN Loans l ON l.LoanID=i.LoanID
WHERE l.LoanCode='WL-L0001' AND i.InstallmentNumber=1;

UPDATE Installments i
JOIN Loans l ON l.LoanID=i.LoanID
SET i.AmountPaid=i.PrincipalDue+i.InterestDue,
    i.PrincipalPaid=i.PrincipalDue,
    i.InterestPaid=i.InterestDue,
    i.PaymentStatus='Paid'
WHERE l.LoanCode='WL-L0001' AND i.InstallmentNumber=1;

INSERT INTO PaymentAllocations
(PaymentID,InstallmentID,Amount,AppliedPrincipal,AppliedInterest,AppliedLateCharge)
SELECT p.PaymentID,p.InstallmentID,p.Amount,p.AppliedPrincipal,p.AppliedInterest,p.AppliedLateCharge
FROM Payments p
WHERE p.TransactionReference='WL-DEMO-REC-0001';

-- Useful query: customer loans with paid and outstanding amounts.
SELECT c.CustomerCode,c.FullName,l.LoanCode,l.PrincipalAmount,l.TotalRepayment,
       COALESCE(SUM(p.Amount),0) AS AmountCollected,
       l.TotalRepayment-COALESCE(SUM(p.Amount),0) AS Outstanding
FROM Customers c
JOIN Loans l ON l.CustomerID=c.CustomerID
LEFT JOIN Installments i ON i.LoanID=l.LoanID
LEFT JOIN Payments p ON p.InstallmentID=i.InstallmentID
GROUP BY c.CustomerID,l.LoanID;

-- Useful query: weekly collection report.
SELECT YEARWEEK(p.PaymentDate,1) AS CollectionWeek,MIN(p.PaymentDate) AS FirstPaymentDate,
       COUNT(*) AS PaymentCount,SUM(p.Amount) AS TotalCollected
FROM Payments p
GROUP BY YEARWEEK(p.PaymentDate,1)
ORDER BY CollectionWeek DESC;

-- Useful query: due and overdue installments by customer.
SELECT c.CustomerCode,c.FullName,l.LoanCode,i.InstallmentNumber,i.DueDate,
       i.PrincipalDue+i.InterestDue+i.AccruedInterestDue-i.AccruedInterestWaived
         +i.LateCharge-i.AmountPaid AS BalanceDue,i.PaymentStatus
FROM Installments i
JOIN Loans l ON l.LoanID=i.LoanID
JOIN Customers c ON c.CustomerID=l.CustomerID
WHERE i.PaymentStatus <> 'Paid'
ORDER BY i.DueDate,c.FullName;

-- Useful query: monthly collections and loan status dashboard aggregates.
SELECT DATE_FORMAT(PaymentDate,'%Y-%m') AS CollectionMonth,SUM(Amount) AS Collected
FROM Payments GROUP BY DATE_FORMAT(PaymentDate,'%Y-%m') ORDER BY CollectionMonth;
SELECT LoanStatus,COUNT(*) AS LoanCount,SUM(PrincipalAmount) AS PrincipalIssued
FROM Loans GROUP BY LoanStatus;
