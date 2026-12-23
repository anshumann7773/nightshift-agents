create table merchants (
    id int primary key,
    name text not null
);

create table payments (
    order_id text primary key,
    merchant_id int not null references merchants,
    customer text not null,
    amount numeric(12, 2) not null,
    note text not null default '',
    status text not null,
    created_at timestamptz not null default now()
);

create index payments_by_merchant on payments (merchant_id, created_at);

-- Every rupee that moved. A refund is a row with a negative amount.
create table charges (
    id bigint generated always as identity primary key,
    order_id text not null,
    bank text not null,
    bank_reference text not null unique,
    amount numeric(12, 2) not null,
    refund_of bigint unique references charges,
    created_at timestamptz not null default now()
);

create index charges_by_order on charges (order_id);

create table balances (
    merchant_id int primary key references merchants,
    amount numeric(14, 2) not null
);

insert into merchants select i, 'Merchant ' || i from generate_series(1, 200) i;
insert into balances select id, 0 from merchants;

-- A day of older payments, so that a missing index hurts as much as it would in a real system.
insert into payments
select 'old-' || i, 1 + i % 200, 'customer-' || i % 50000, (100 + i % 9000) / 10.0, '', 'paid',
       now() - interval '1 day' * i / 1200000
from generate_series(1, 1200000) i;

-- The agents' SQL tool logs in as this user, so not even a trick can make it write.
do $$ begin
    create role shop_reader login password 'reader';
exception when duplicate_object then null;
end $$;
grant select on all tables in schema public to shop_reader;
