-- The joins in fct_observation must not drop or duplicate observations.
select s.n as staged, m.n as modelled
from (select count(*) n from {{ ref('stg_observation') }}) s,
     (select count(*) n from {{ ref('fct_observation') }}) m
where s.n <> m.n
