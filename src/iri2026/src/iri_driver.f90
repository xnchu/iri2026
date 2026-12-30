program iri_driver
!! Command-line driver for the IRI-2026 International Reference Ionosphere.
!!
!! Updated to IRI-2026 by Xiangning Chu, Laboratory for Atmospheric and Space
!! Physics (LASP), University of Colorado Boulder, 2026.
!! Derived from the iri2020 driver by Michael Hirsch / space-physics
!! (https://github.com/space-physics/iri2020, MIT license).
!! The IRI model is developed by D. Bilitza and the COSPAR/URSI IRI Working
!! Group (https://irimodel.org).
!!
!! usage (the working directory must hold the model data files):
!!   iri2026_driver year month day hour minute second glat glon alt_min alt_max alt_step [f1_model]
!!     one point. TEC, OARR(37), is integrated from 0 km to the larger of alt_min and alt_max
!!   iri2026_driver --batch [f1_model]
!!     many points: reads one point per line from stdin until end of file and writes for each
!!     point the same output as the first form, then flushes stdout. A line holds the 11 numbers
!!     of the first form, optionally followed by the F1 model of this point (default: the one of
!!     the command line) and by 1 or 0 for TEC computed or not (default 1). Without TEC,
!!     OARR(37) and OARR(38) are -1, the values of IRI_SUB.
!!   iri2026_driver --version

use, intrinsic:: iso_fortran_env, only: stderr=>error_unit, stdin=>input_unit, stdout=>output_unit

implicit none

integer, parameter :: jmag = 0
integer :: ymdhms(6)
real :: glat, glon
real :: alt_km_range(3)

!> switches of IRI_SUB, set once from the table below and the F1 model name
logical :: jf_default(50)
character(1024) :: argv
integer :: i, nargs
logical :: batch, known

!> index table of apf107.dat, as declared in irifun.for
integer :: aap(27000,9), nf107
real :: af107(27000,3)
common /apfa/ aap, af107, nf107

!> Printed by --version and checked by build.py. Increase the number here and in build.py
!> when existing installations must rebuild the driver.
character(*), parameter :: driver_version = 'iri2026_driver 7'

!> IRI_SUB computes at most this number of heights per call (nummax in irisub.for). With an
!> altitude range that gives none or more, or with a step that is zero, denormal or not finite, the
!> driver stops with exit status 3, see base.py.
integer, parameter :: max_heights = 1000

!> jf switch description: comment block at the top of IRI_SUB in irisub.for
!> and https://irimodel.org/IRI-Switches-options.pdf
!> The "standard version" column of that table is the IRI-2026 recommended
!> set (also applied by iritest.for): jf(4,5,6,23,30,33,35,39,40,47)=.false.,
!> all others .true.  This driver keeps two wrapper choices from iri2020:
!> jf(22)=.false. (ion densities in m^-3) and jf(34)=.false. (messages off).

jf_default = .true.
!> jf(4) = .false. B0,B1: ABT-2009 (jf(31)) instead of Bil-2000 table  (IRI-2026 default)
!> jf(5) = .false. foF2: URSI coefficients instead of CCIR              (IRI-2026 default)
!> jf(6) = .false. Ni: RBV-2010 & TBT-2015 instead of DS-1995 & DY-1985 (IRI-2026 default)
jf_default(4:6) = .false.
!> jf(22) = .false. ion densities in m^-3 instead of percent            (wrapper choice, as iri2020)
!> jf(23) = .false. Te topside: TBPS-2026 instead of Bil-1985           (IRI-2026 default)
jf_default(22:23) = .false.
!> jf(30) = .false. with jf(29)=.true.: IRIcor2 topside                 (IRI-2026 default)
jf_default(30) = .false.
!> jf(33) = .false. auroral boundary model off                          (IRI-2026 default)
jf_default(33) = .false.
!> jf(34) = .false. messages off                                        (wrapper choice, as iri2020)
jf_default(34) = .false.
!> jf(35) = .false. foE storm model off                                 (IRI-2026 default)
jf_default(35) = .false.
!> jf(39) = .false. hmF2 from new models instead of M3000F2             (IRI-2026 default)
!> jf(40) = .false. hmF2: Shubin-COSMIC model instead of AMTB           (IRI-2026 default)
jf_default(39:40) = .false.
!> jf(47) = .false. CGM coordinate computation off                      (IRI-2026 default)
jf_default(47) = .false.
!> jf(19), jf(20): F1 layer model, set below from the optional 12th argument
!>   name       jf(19) jf(20)
!>   scotto       T      T     Scotto et al. 1997 occurrence probability  (default, IRI-2026 default)
!>   ducharme     F      T     Ducharme et al. 1973
!>   scotto_l     T      F     Scotto et al. 1997 with L condition
!>   none         F      F     no F1 layer
!> New in IRI-2026, left at their .true. defaults:
!> jf(38) IBP-2023 plasma bubble probability -> OARR(92)
!> jf(42) Te-TBPS with PF10.7 dependence
!> jf(45),jf(46) sporadic-E occurrence probability ESPROB -> OARR(91)
!> jf(48) Ti Truhlik-2021;  jf(49) Ozhogin plasmasphere;  jf(50) without plasmapause
!> jf(12) left .true. as in iri2020 (messages to KONSOL; irrelevant with jf(34)=.false.)

! --- command line input
nargs = command_argument_count()
if (nargs == 1) then
  call get_command_argument(1, argv)
  if (argv == '--version') then
    print '(a)', driver_version
    stop
  endif
  !> for tests: compare the loader of apf107.dat below with readapf107 in irifun.for
  if (argv == '--check-indices') then
    if (.not. indices_identical()) stop 1
    stop
  endif
endif

batch = .false.
if (nargs == 1 .or. nargs == 2) then
  call get_command_argument(1, argv)
  batch = argv == '--batch'
endif

if (.not. batch .and. nargs /= 11 .and. nargs /= 12) then
  write(stderr,*) 'need input parameters: year month day hour minute second glat glon min_alt_km max_alt_km step_alt_km', &
    ' [f1_model: scotto (default), ducharme, scotto_l, none]'
  stop 1
endif

if (nargs == 12 .or. nargs == 2) then
  call get_command_argument(nargs, argv)
  call set_f1_model(argv, jf_default, known)
  if (.not. known) then
    write(stderr,*) 'unknown F1 model "', trim(argv), '"; use scotto, ducharme, scotto_l or none'
    error stop 'unknown F1 model name'
  endif
endif

if (batch) then
  call load_indices()
  call run_batch()
else
  do i=1,6
    call get_command_argument(i,argv)
    read(argv,*) ymdhms(i)
  enddo

  call get_command_argument(7, argv)
  read(argv,*) glat

  call get_command_argument(8, argv)
  read(argv,*) glon

  do i = 1,3
    call get_command_argument(8+i, argv)
    read(argv,*) alt_km_range(i)
  enddo

  call load_indices()
  call run_point(ymdhms, glat, glon, alt_km_range, jf_default, .true.)
endif

contains


subroutine set_f1_model(name, jf, known)
!! jf(19), jf(20) of the F1 layer model, see the table above
character(*), intent(in) :: name
logical, intent(inout) :: jf(50)
logical, intent(out) :: known

known = .true.
select case (name)
case ('scotto')
  jf(19:20) = .true.
case ('ducharme')
  jf(19) = .false.
  jf(20) = .true.
case ('scotto_l')
  jf(19) = .true.
  jf(20) = .false.
case ('none')
  jf(19:20) = .false.
case default
  known = .false.
end select
end subroutine set_f1_model


subroutine load_indices()
!! read the indices files once per process
logical :: fast

call read_ig_rz       !< ig_rz.dat, irifun.for
call load_apf107(fast)
end subroutine load_indices


subroutine load_apf107(fast)
!! fill COMMON /apfa/ from apf107.dat as readapf107 in irifun.for does, about 10 times faster.
!! A file that is not exactly as expected is left to readapf107 (fast = .false.).
logical, intent(out) :: fast

call read_apf107_stream(fast)
if (fast) return

aap = 0
af107 = 0
nf107 = 0
call readapf107
end subroutine load_apf107


subroutine read_apf107_stream(ok)
!! one read of the whole file, then FORMAT(3I3,9I3,I3,3F5.1): 54 characters and LF or CR LF
logical, intent(out) :: ok
integer, parameter :: nchar = 54
character, parameter :: LF = achar(10), CR = achar(13)

character(:), allocatable :: buf
integer :: u, ios, nbytes, nrec, i, j, p, ival(13)
real :: f(3)
logical :: good

ok = .false.
open(newunit=u, file='apf107.dat', access='stream', form='unformatted', &
  status='old', action='read', iostat=ios)
if (ios /= 0) return
inquire(unit=u, size=nbytes)
if (nbytes < nchar+1) then
  close(u)
  return
endif
allocate(character(nbytes) :: buf)
read(u, iostat=ios) buf
close(u)
if (ios /= 0) return

!> the first line gives the record length, all others must have the same
nrec = nchar + 1
if (buf(nrec:nrec) == CR) nrec = nrec + 1
if (mod(nbytes, nrec) /= 0 .or. nbytes/nrec > size(aap, 1)) return

do i = 1,nbytes/nrec
  p = (i-1)*nrec
  if (buf(p+nrec:p+nrec) /= LF) return
  if (nrec == nchar+2 .and. buf(p+nrec-1:p+nrec-1) /= CR) return

  !> year month day, 8 3-hour ap, daily ap, sunspot number
  do j = 1,13
    call parse_int(buf(p+3*j-2:p+3*j), ival(j), good)
    if (.not. good) return
  enddo
  !> F10.7 of the day, 81-day and 365-day average
  do j = 1,3
    call parse_tenths(buf(p+5*j+35:p+5*j+39), f(j), good)
    if (.not. good) return
  enddo

  !> missing averages, as in readapf107
  if (f(2) < -4.) f(2) = f(1)
  if (f(3) < -4.) f(3) = f(1)
  aap(i,:) = ival(4:12)
  af107(i,:) = f
enddo
nf107 = nbytes/nrec
ok = .true.
end subroutine read_apf107_stream


pure subroutine parse_int(field, val, ok)
!! right-adjusted integer: blanks, optional minus sign, digits
character(3), intent(in) :: field
integer, intent(out) :: val
logical, intent(out) :: ok
integer :: k, digit
logical :: started, negative

!> started: after the first digit or the minus sign only digits may follow
started = .false.
negative = .false.
ok = .false.
val = 0
do k = 1,3
  digit = iachar(field(k:k)) - iachar('0')
  if (digit >= 0 .and. digit <= 9) then
    val = 10*val + digit
    started = .true.
  elseif (started) then
    return
  elseif (field(k:k) == '-') then
    negative = .true.
    started = .true.
  elseif (field(k:k) /= ' ') then
    return
  endif
enddo
if (negative) val = -val
!> the last character must be a digit
ok = digit >= 0 .and. digit <= 9
end subroutine parse_int


pure subroutine parse_tenths(field, val, ok)
!! right-adjusted number with exactly one decimal
character(5), intent(in) :: field
real, intent(out) :: val
logical, intent(out) :: ok
integer :: m, tenth

val = 0
call parse_int(field(1:3), m, ok)
if (.not. ok) return
tenth = iachar(field(5:5)) - iachar('0')
ok = field(4:4) == '.' .and. tenth >= 0 .and. tenth <= 9
if (.not. ok) return
if (index(field(1:3), '-') > 0) then
  m = 10*m - tenth
  ok = m /= 0         !< leave -0.0 to readapf107
else
  m = 10*m + tenth
endif
!> The division in double precision gives the correctly rounded value, as the formatted read.
!> real(m)/10.0 does not with ifx, which by default multiplies by 0.1 instead.
val = real(dble(m) / 10d0)
end subroutine parse_tenths


logical function indices_identical() result(same)
!! compare load_apf107 with readapf107, print one line
integer, allocatable :: aap1(:,:)
real, allocatable :: af1(:,:)
integer :: n1, i, j
logical :: fast
character(:), allocatable :: loader

call load_apf107(fast)
if (fast) then
  loader = 'fast loader'
else
  loader = 'fallback to readapf107'
endif
allocate(aap1, source=aap)
allocate(af1, source=af107)
n1 = nf107

aap = 0
af107 = 0
nf107 = 0
call readapf107

same = n1 == nf107
if (.not. same) then
  print '(3a,i0,a,i0)', 'indices differ (', loader, '): number of lines ', n1, ' /= ', nf107
  return
endif

do i = 1,nf107
  do j = 1,9
    if (aap1(i,j) == aap(i,j)) cycle
    print '(3a,i0,a,i0,a,i0,a,i0)', 'indices differ (', loader, '): line ', i, ' ap ', j, ': ', &
      aap1(i,j), ' /= ', aap(i,j)
    same = .false.
    return
  enddo
  do j = 1,3
    if (af1(i,j) == af107(i,j)) cycle
    print '(3a,i0,a,i0,a,es16.8,a,es16.8)', 'indices differ (', loader, '): line ', i, ' F10.7 ', j, ': ', &
      af1(i,j), ' /= ', af107(i,j)
    same = .false.
    return
  enddo
enddo

if (fast) then
  print '(a,i0)', 'indices identical ', nf107
else
  print '(a,i0,3a)', 'indices identical ', nf107, ' (', loader, ')'
endif
end function indices_identical


subroutine run_batch()
!! run the points given on stdin, one per line
character(1024) :: line
integer :: nline, ios
logical :: jf(50), tec

nline = 0
do
  read(stdin, '(a)', iostat=ios) line
  if (is_iostat_end(ios)) exit
  nline = nline + 1
  if (ios == 0) call parse_point(line, jf, tec, ios)
  if (ios /= 0) then
    write(stderr, '(a,i0,a)') 'malformed input line ', nline, &
      ': need year month day hour minute second glat glon alt_min alt_max alt_step [f1_model [1|0]]'
    error stop 'malformed input line'
  endif
  call run_point(ymdhms, glat, glon, alt_km_range, jf, tec)
  !> a caller that keeps this process for several requests reads the point now
  flush(stdout)
enddo
end subroutine run_batch


subroutine parse_point(line, jf, tec, ios)
!! read ymdhms, glat, glon, alt_km_range and the optional F1 model and TEC flag from the line;
!! ios /= 0 if it is not 11 numbers, or 11 numbers and a known F1 model, or these and 0 or 1
character(*), intent(inout) :: line
logical, intent(out) :: jf(50), tec
integer, intent(out) :: ios
integer :: k, nvalue, itec
character(16) :: f1
logical :: known

!> tab and carriage return count as blanks
do k = 1,len(line)
  if (iachar(line(k:k)) < 32) line(k:k) = ' '
enddo

nvalue = 0
if (line(1:1) /= ' ') nvalue = 1
do k = 2,len(line)
  if (line(k:k) /= ' ' .and. line(k-1:k-1) == ' ') nvalue = nvalue + 1
enddo

!> a list-directed read takes , ; / * as separators, end of the list or repeat count, and could
!> leave a value of the previous point unchanged
ios = 1
jf = jf_default
tec = .true.
if (nvalue < 11 .or. nvalue > 13 .or. scan(line, ',;/*"''') /= 0) return
select case (nvalue)
case (11)
  read(line, *, iostat=ios) ymdhms, glat, glon, alt_km_range
case (12)
  read(line, *, iostat=ios) ymdhms, glat, glon, alt_km_range, f1
case (13)
  read(line, *, iostat=ios) ymdhms, glat, glon, alt_km_range, f1, itec
end select
if (ios /= 0) return

if (nvalue >= 12) then
  call set_f1_model(f1, jf, known)
  if (.not. known) ios = 1
endif
if (nvalue == 13) then
  if (itec /= 0 .and. itec /= 1) ios = 1
  tec = itec == 1
endif
end subroutine parse_point


subroutine run_point(ymdhms, glat, glon, alt_km_range, jf_point, tec)
!! run the model for one point and print the profile and OARR
integer, intent(in) :: ymdhms(6)
real, intent(in) :: glat, glon
real, intent(in) :: alt_km_range(3)
logical, intent(in) :: jf_point(50)   !< switches of this point
logical, intent(in) :: tec            !< compute TEC

logical :: jf(50), jf_tec(50)
integer :: iyyyy, mmdd, Nalt, i
real :: dhour
!> arguments of IRI_SUB and IRITEC. IRI_SUB changes its longitude argument (adds 360 to a negative
!> one), and IRITEC is called with the changed value, as before.
real :: lat, lon, alt(3)
real, save :: outf(20,max_heights)
real :: oarr(100), oarr_tec(100)
real :: tecbo, tecto, tec_top, span, steps
real, allocatable :: altkm(:)

!> The number of heights is int(steps) + 1. Checked before the conversion to integer, which a large
!> number would overflow and which makes 0 of a number between -1 and 0, a step of the wrong sign.
!> The step is checked by itself, before the division. A denormal step is 0 in an ifx build and not
!> in a gfortran build. ifx by default assumes that there are no NaNs, so the result of a comparison
!> with NaN is not certain: 0/0 is never computed, and a NaN step is accepted only if both checks
!> fail to refuse it. The signs of span and step are compared, not only the quotient: that of a
!> small span and a very large step of the other sign is -0. base.py has the same check.
span = alt_km_range(2) - alt_km_range(1)
steps = -1
if (abs(alt_km_range(3)) >= tiny(span) .and. abs(alt_km_range(3)) <= huge(span)) then
  if (span == 0 .or. ((span > 0) .eqv. (alt_km_range(3) > 0))) steps = span / alt_km_range(3)
endif
if (.not. (steps >= 0 .and. steps < max_heights)) then
  write(stderr, '(a,3(1x,g0),a,i0,a)') 'altitude (km) min, max, step', alt_km_range, &
    ': IRI computes 1 to ', max_heights, ' heights per call'
  stop 3
endif

Nalt = int(steps) + 1
allocate(altkm(Nalt))

altkm(1) = alt_km_range(1)
do i = 2,Nalt
  altkm(i) = altkm(i-1) + alt_km_range(3)
enddo

iyyyy = ymdhms(1)
mmdd = ymdhms(2) * 100 + ymdhms(3)
dhour = ymdhms(4) + ymdhms(5) / 60. + ymdhms(6) / 3600.

lat = glat
lon = glon
alt = alt_km_range

!> every point starts as in a new process; IRI_SUB can change jf
jf = jf_point
outf = 0
oarr = 0

!> dhour+25 selects Universal Time
call IRI_SUB(JF, JMAG, lat, lon, IYYYY, MMDD, DHOUR+25., &
     alt(1), alt(2), alt(3), &
     OUTF,OARR)

!> TEC from 0 km to the top of the requested altitude range. The top is the higher end of the range,
!> which is the first number if the range is descending. iri2020 and the drivers up to version 6
!> integrated to the second number. The highest height of an ascending profile is below the top if
!> the step does not divide the span.
!> IRITEC(ALATI,ALONG,jmag,jf,iy,md,hour,hbeg,hend,hstep,oarr,tecbo,tecto) in iritec.for
!> IRITEC runs IRI_SUB at every step and uses only the electron density. The switches of the
!> quantities that do not change it are off: Te and Ti (2), ions (3), ion drift (21),
!> spread F (28), plasma bubbles (38), sporadic E (45, 46). IRITEC therefore gets its own OARR.
!> This holds for the switches of this driver. With jf(1) false and jf(3) true the electron density
!> would be off in IRITEC (NODEN in IRI_SUB), so it must not be used with other switch sets.
if (tec) then
  jf_tec = jf
  jf_tec([2, 3, 21, 28, 38, 45, 46]) = .false.
  oarr_tec = oarr
  tec_top = max(alt_km_range(1), alt_km_range(2))
  call IRITEC(lat, lon, jmag, jf_tec, iyyyy, mmdd, dhour+25., &
              0., tec_top, 0.1, &
              oarr_tec, tecbo, tecto)

  oarr(37) = tecbo + tecto
  oarr(38) = tecto / oarr(37) * 100
else
  !> as IRI_SUB returns them
  oarr(37) = -1
  oarr(38) = -1
endif

!> altitude, then OUTF(1:11): Ne Tn Ti Te O+ H+ He+ O2+ NO+ Cluster N+
do i = 1,Nalt
  print '(F10.3, 11ES16.8)', altkm(i), outf(:11,i)
enddo

!> OARR(1:100); see the OARR table in irisub.for.  OARR(100) = foF2 (local patch).
print '(/,100ES16.8)', oarr
end subroutine run_point

end program
