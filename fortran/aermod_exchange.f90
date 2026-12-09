      module aermod_exchange

!!    ~ ~ ~ PURPOSE ~ ~ ~
!!    External stepping and exchange mode for coupling AERMOD through the
!!    Basic Model Interface (BMI). The mode is off unless AERMOD is started
!!    with --exchange as its last argument; with it off, none of this code
!!    changes what AERMOD does.
!!
!!    In exchange mode AERMOD pauses once an hour, at the top of the hour
!!    loop, before the hour's meteorology is read, and waits for commands on
!!    standard input. Values read while paused are those of the hour just
!!    completed. Values set while paused are put in place for the next hour
!!    after AERMOD has read that hour's own emissions (exch_apply), so the
!!    hourly emissions file doesn't overwrite them, and apply to that hour
!!    only; after it AERMOD goes back to its own inputs.
!!
!!    The hour's values at every receptor, for every source group and output
!!    type, are summed where AERMOD sums them (SUMVAL, SUMBACK, SUMBACK_NO2,
!!    SUMVALPSD), in the same order, so they are AERMOD's own 1-hour values
!!    to the bit, in AERMOD's output units, background included where the
!!    group has it.
!!
!!    Replies go to standard output, one per line, each starting with "@".
!!    Arrays cross as raw 8-byte reals after a line that gives their length
!!    (@bin n out, @send in), through the C helpers in exchange_io.c.
!!    AERMOD's own console messages go to exchange.log in the run folder.
!!    The protocol follows swatplus-bmi's (docs/exchange.md).

      use, intrinsic :: iso_c_binding, only : c_int, c_char, c_size_t, c_double
      use, intrinsic :: ieee_arithmetic, only : ieee_is_finite, ieee_is_nan, ieee_value, ieee_quiet_nan

      implicit none

      private
      public :: xch_sum, xch_hr, exch_argc, exch_pause, exch_apply, exch_end

      logical :: xch_sum = .false.        !! sum the hour's values (set once the run has started)
      real(8), dimension(:,:,:), allocatable :: xch_hr   !! the hour's values (receptor, group, type)

      integer, parameter :: protocol = 1  !! protocol version
      logical :: xch_on = .false.         !! exchange mode is on
      integer(c_int) :: bin_in = -1       !! the command channel's descriptor, for arrays in
      integer(c_int) :: bin_out = -1      !! the reply channel's, for replies and arrays out
      logical :: started = .false.        !! the start line has been sent
      integer :: hours_done = 0           !! hours of meteorology passed through (exch_apply)
      integer :: run_left = 0             !! hours to run before the next pause
      logical :: run_free = .false.       !! run to the end without pausing

      !! the hour last put in place
      integer :: hr_date = 0              !! YYYYMMDDHH
      logical :: hr_calm = .false.
      logical :: hr_miss = .false.

      !! values set for the next hour, by source
      real(8), dimension(:), allocatable :: q_set, ts_set, vs_set
      logical, dimension(:), allocatable :: q_on, ts_on, vs_on
      !! AERMOD's own values while set ones stand in, put back at the next pause
      real(8), dimension(:), allocatable :: q_own, ts_own, vs_own
      logical :: put_back = .false.
      !! the values used in the hour just done
      real(8), dimension(:), allocatable :: q_used, ts_used, vs_used

      interface
        function axc_dup (fd) bind(c, name="axc_dup")
          import :: c_int
          integer(c_int), value :: fd
          integer(c_int) :: axc_dup
        end function axc_dup
        function axc_read (fd, buf, n) bind(c, name="axc_read")
          import :: c_int, c_size_t, c_double
          integer(c_int), value :: fd
          real(c_double), dimension(*) :: buf
          integer(c_size_t), value :: n
          integer(c_int) :: axc_read
        end function axc_read
        function axc_write (fd, buf, n) bind(c, name="axc_write")
          import :: c_int, c_size_t, c_double
          integer(c_int), value :: fd
          real(c_double), dimension(*) :: buf
          integer(c_size_t), value :: n
          integer(c_int) :: axc_write
        end function axc_write
        function axc_write_line (fd, line, n) bind(c, name="axc_write_line")
          import :: c_int, c_char, c_size_t
          integer(c_int), value :: fd
          character(kind=c_char), dimension(*) :: line
          integer(c_size_t), value :: n
          integer(c_int) :: axc_write_line
        end function axc_write_line
      end interface

      contains

!!    --------------------------------------------------------------------
      integer function exch_argc ()

!!    called in place of command_argument_count() in AERMOD's main program:
!!    turns exchange mode on when --exchange is the last argument, returns
!!    the count without it, opens the reply channels and moves console
!!    messages to exchange.log

      character(len=64) :: arg
      integer :: i, n

      n = command_argument_count()
      exch_argc = n
      do i = 1, n
        call get_command_argument (i, arg)
        if (trim(arg) == "--exchange") then
          if (i /= n) then
            write (0, '(a)') "aermod: --exchange must be the last argument"
            error stop 2
          end if
          xch_on = .true.
          exch_argc = n - 1
        end if
      end do
      if (.not. xch_on) return

      bin_in = axc_dup (0_c_int)
      bin_out = axc_dup (1_c_int)
      if (bin_in < 0 .or. bin_out < 0) then
        write (0, '(a)') "exchange mode: can't duplicate standard input and output"
        error stop 5
      end if

      !! replies have standard output to themselves; unit 6 (the console) goes to a file
      open (6, file="exchange.log", action="write", status="replace")

      end function exch_argc

!!    --------------------------------------------------------------------
      subroutine start

!!    the first pause: checks the run can be stepped, sizes the arrays and
!!    sends the start line

      use main1, only : numsrc, numrec, numgrp, numtyp, l_maxdcont, runttrm2

      if (l_maxdcont) call refuse ("MAXDCONT (it saves each hour's emissions before they can be set)")
      if (runttrm2) call refuse ("TTRM2 (the TTRM comparison option)")

      allocate (xch_hr(numrec, numgrp, numtyp))
      xch_hr = 0.d0
      allocate (q_set(numsrc), ts_set(numsrc), vs_set(numsrc))
      allocate (q_on(numsrc), ts_on(numsrc), vs_on(numsrc))
      allocate (q_own(numsrc), ts_own(numsrc), vs_own(numsrc))
      allocate (q_used(numsrc), ts_used(numsrc), vs_used(numsrc))
      q_set = 0.d0; ts_set = 0.d0; vs_set = 0.d0
      q_on = .false.; ts_on = .false.; vs_on = .false.
      q_own = 0.d0; ts_own = 0.d0; vs_own = 0.d0
      q_used = 0.d0; ts_used = 0.d0; vs_used = 0.d0

      xch_sum = .true.
      started = .true.
      call reply ("@start " // itoa(protocol) // " " // itoa(numsrc) // " " // itoa(numrec) // " " // &
                  itoa(numgrp) // " " // itoa(numtyp))

      end subroutine start

!!    --------------------------------------------------------------------
      subroutine refuse (what)

      character(len=*), intent(in) :: what

      call reply ("@error exchange mode does not support " // what)
      write (0, '(a)') "exchange mode does not support " // what
      error stop 4

      end subroutine refuse

!!    --------------------------------------------------------------------
      subroutine exch_pause

!!    called in HRLOOP at the top of each pass of the hour loop, before
!!    METEXT: puts AERMOD's own values back, reports the hours done and
!!    waits for commands

      if (.not. xch_on) return
      if (.not. started) call start

      call restore_own
      if (run_free .or. run_left > 0) return
      call reply ("@paused " // itoa(hours_done) // " " // itoa(hr_date))
      call serve (.false.)

      end subroutine exch_pause

!!    --------------------------------------------------------------------
      subroutine exch_apply

!!    called in HRLOOP once the hour's meteorology, emissions, background,
!!    ozone and NOx are read, and before the hour is computed: puts values
!!    set while paused in place for this hour, then forgets them

      use main1, only : numsrc, aqs, ats, avs, fulldate, clmhr, msghr

      integer :: i

      if (.not. xch_on) return

      hours_done = hours_done + 1
      if (run_left > 0) run_left = run_left - 1
      hr_date = fulldate
      hr_calm = clmhr
      hr_miss = msghr
      xch_hr = 0.d0

      put_back = any(q_on) .or. any(ts_on) .or. any(vs_on)
      do i = 1, numsrc
        q_own(i) = aqs(i)
        ts_own(i) = ats(i)
        vs_own(i) = avs(i)
        if (q_on(i)) aqs(i) = q_set(i)
        !! as AERMOD treats an hourly emissions file's values (HRQEXT)
        if (ts_on(i)) then
          ats(i) = ts_set(i)
          if (ats(i) == 0.d0) ats(i) = -1.0d-5
        end if
        if (vs_on(i)) then
          avs(i) = vs_set(i)
          if (avs(i) < 1.0d-5) avs(i) = 1.0d-5
        end if
        q_used(i) = aqs(i)
        ts_used(i) = ats(i)
        vs_used(i) = avs(i)
      end do
      q_on = .false.
      ts_on = .false.
      vs_on = .false.

      end subroutine exch_apply

!!    --------------------------------------------------------------------
      subroutine restore_own

      use main1, only : aqs, ats, avs

      if (.not. put_back) return
      aqs(1:size(q_own)) = q_own
      ats(1:size(ts_own)) = ts_own
      avs(1:size(vs_own)) = vs_own
      put_back = .false.

      end subroutine restore_own

!!    --------------------------------------------------------------------
      subroutine exch_end

!!    called in HRLOOP after the hour loop: reports the end and waits until
!!    told to finish, then AERMOD writes its tables and files

      use main1, only : runerr

      if (.not. xch_on) return
      if (.not. started) call start

      call restore_own
      if (runerr) then
        call reply ("@ended " // itoa(hours_done) // " " // itoa(hr_date) // " error")
      else
        call reply ("@ended " // itoa(hours_done) // " " // itoa(hr_date))
      end if
      if (.not. run_free) call serve (.true.)

      end subroutine exch_end

!!    --------------------------------------------------------------------
      subroutine serve (at_end)

!!    reads and answers commands until one lets the run go on

      logical, intent(in) :: at_end
      character(len=4096) :: line
      character(len=64) :: word, name
      integer :: ios, n, i
      real(8) :: v

      do
        read (5, '(a)', iostat=ios) line
        if (ios /= 0) then
          !! the caller is gone: stop where we are
          error stop 3
        end if
        word = ""
        read (line, *, iostat=ios) word

        select case (trim(word))

        case ("run")
          n = 1
          read (line, *, iostat=ios) word, n
          if (ios /= 0) n = 1
          if (at_end) then
            call reply ("@error the run has ended; send finish")
          else if (n < 1) then
            call reply ("@error run needs an hour count of 1 or more")
          else
            run_left = n
            return
          end if

        case ("finish")
          !! run to the end without pausing and let AERMOD complete
          run_free = .true.
          return

        case ("info")
          call send_info

        case ("names")
          read (line, *, iostat=ios) word, name
          if (ios /= 0) then
            call reply ("@error names needs sources, source_types, groups or types")
          else
            call send_names (trim(name))
          end if

        case ("get")
          read (line, *, iostat=ios) word, name
          if (ios /= 0) then
            call reply ("@error get needs a variable name")
          else
            call send_values (trim(name))
          end if

        case ("set")
          read (line, *, iostat=ios) word, name, i, v
          if (ios /= 0) then
            call reply ("@error set needs a variable name, a 1-based source index and a value")
          else if (at_end) then
            call reply ("@error the run has ended; nothing left to set")
          else
            call set_one (trim(name), i, v)
          end if

        !! a command with an array to follow is refused before @send, so the caller
        !! sends no bytes; after @send it sends exactly the count given
        case ("setv")
          read (line, *, iostat=ios) word, name, n
          if (ios /= 0 .or. n < 0) then
            call reply ("@error setv needs a variable name and a value count")
          else if (at_end) then
            call reply ("@error the run has ended; nothing left to set")
          else
            call set_all (trim(name), n)
          end if

        case ("ping")
          call reply ("@ok")

        case ("echo")
          !! the array sent, sent back: a check of the channel itself
          read (line, *, iostat=ios) word, n
          if (ios /= 0 .or. n < 0) then
            call reply ("@error echo needs a value count")
          else
            call echo (n)
          end if

        case ("stop")
          !! stop now, without completing the run
          call reply ("@bye")
          stop

        case default
          call reply ("@error unknown command: " // trim(word))

        end select
      end do

      end subroutine serve

!!    --------------------------------------------------------------------
      subroutine send_info

      use main1, only : numsrc, numrec, numgrp, numtyp, isdate, iedate

      call reply ("@info " // itoa(protocol) // " " // itoa(numsrc) // " " // itoa(numrec) // " " // &
                  itoa(numgrp) // " " // itoa(numtyp) // " " // itoa(isdate) // " " // itoa(iedate))

      end subroutine send_info

!!    --------------------------------------------------------------------
      subroutine send_names (kind)

!!    AERMOD's identifiers, which never hold spaces, on one line

      use main1, only : numsrc, numgrp, numtyp, srcid, srctyp, grpid, outtyp

      character(len=*), intent(in) :: kind
      character(len=:), allocatable :: out
      integer :: i

      select case (kind)
      case ("sources")
        out = "@names " // itoa(numsrc)
        do i = 1, numsrc
          out = out // " " // trim(srcid(i))
        end do
      case ("source_types")
        out = "@names " // itoa(numsrc)
        do i = 1, numsrc
          out = out // " " // trim(srctyp(i))
        end do
      case ("groups")
        out = "@names " // itoa(numgrp)
        do i = 1, numgrp
          out = out // " " // trim(grpid(i))
        end do
      case ("types")
        out = "@names " // itoa(numtyp)
        do i = 1, numtyp
          out = out // " " // trim(outtyp(i))
        end do
      case default
        call reply ("@error unknown names: " // kind // " (sources, source_types, groups or types)")
        return
      end select
      call reply (out)

      end subroutine send_names

!!    --------------------------------------------------------------------
      subroutine send_values (name)

      use main1, only : numsrc, numrec, srctyp, axr, ayr, azelev, azhill, azflag, axs, ays

      character(len=*), intent(in) :: name
      real(8), dimension(:), allocatable :: val
      integer :: i

      select case (name)
      case ("hourly_value")
        !! receptor fastest, then group, then output type
        val = reshape(xch_hr, [size(xch_hr)])
      case ("hour")
        val = [dble(hr_date), merge(1.d0, 0.d0, hr_calm), merge(1.d0, 0.d0, hr_miss)]
      case ("receptor_x")
        val = axr(1:numrec)
      case ("receptor_y")
        val = ayr(1:numrec)
      case ("receptor_elevation")
        val = azelev(1:numrec)
      case ("receptor_hill_height")
        val = azhill(1:numrec)
      case ("receptor_flagpole")
        val = azflag(1:numrec)
      case ("source_x")
        val = axs(1:numsrc)
      case ("source_y")
        val = ays(1:numsrc)
      case ("emission_rate")
        val = q_used
      case ("exit_temperature", "exit_velocity")
        if (name == "exit_temperature") then
          val = ts_used
        else
          val = vs_used
        end if
        do i = 1, numsrc
          if (srctyp(i)(1:5) /= "POINT") val(i) = ieee_value(1.d0, ieee_quiet_nan)
        end do
      case default
        call reply ("@error unknown variable: " // name)
        return
      end select
      call send_array (val)

      end subroutine send_values

!!    --------------------------------------------------------------------
      subroutine set_one (name, i, v)

      use main1, only : numsrc

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      real(8), intent(in) :: v
      character(len=256) :: msg

      if (i < 1 .or. i > numsrc) then
        call reply ("@error source index " // itoa(i) // " is outside 1.." // itoa(numsrc))
        return
      end if
      if (.not. ieee_is_finite(v)) then
        call reply ("@error " // name // " must be a finite number")
        return
      end if
      msg = ""
      call check_source (name, i, msg)
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      call put (name, i, v)
      call reply ("@ok")

      end subroutine set_one

!!    --------------------------------------------------------------------
      subroutine set_all (name, n)

!!    one value per source; NaN leaves a source to AERMOD. All or nothing:
!!    one value refused refuses them all

      use main1, only : numsrc

      character(len=*), intent(in) :: name
      integer, intent(in) :: n
      real(8), dimension(:), allocatable :: val
      character(len=256) :: msg
      integer :: i

      if (.not. settable(name)) then
        call reply ("@error " // name // " can't be set (emission_rate, exit_temperature, exit_velocity)")
        return
      end if
      if (n /= numsrc) then
        call reply ("@error setv " // name // " needs one value per source, " // itoa(numsrc))
        return
      end if
      allocate (val(n))
      call reply ("@send")
      call get_bytes (val, 8_c_size_t * size(val, kind=c_size_t))

      msg = ""
      do i = 1, n
        if (ieee_is_nan(val(i))) cycle
        if (.not. ieee_is_finite(val(i))) then
          msg = name // " for source " // itoa(i) // " is not finite"
        else
          call check_source (name, i, msg)
        end if
        if (msg /= "") exit
      end do
      if (msg /= "") then
        call reply ("@error " // trim(msg))
        return
      end if
      do i = 1, n
        if (.not. ieee_is_nan(val(i))) call put (name, i, val(i))
      end do
      call reply ("@ok")

      end subroutine set_all

!!    --------------------------------------------------------------------
      logical function settable (name)

      character(len=*), intent(in) :: name

      settable = name == "emission_rate" .or. name == "exit_temperature" .or. name == "exit_velocity"

      end function settable

!!    --------------------------------------------------------------------
      subroutine check_source (name, i, msg)

!!    leaves msg empty if source i takes name as given

      use main1, only : srctyp, srcid

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      character(len=*), intent(inout) :: msg

      if (.not. settable(name)) then
        msg = name // " can't be set (emission_rate, exit_temperature, exit_velocity)"
      else if (name /= "emission_rate" .and. trim(srctyp(i)) /= "POINT") then
        !! capped and horizontal stacks have their parameters adjusted at setup
        msg = name // " can be set only for POINT sources; " // trim(srcid(i)) // " is " // trim(srctyp(i))
      end if

      end subroutine check_source

!!    --------------------------------------------------------------------
      subroutine put (name, i, v)

      character(len=*), intent(in) :: name
      integer, intent(in) :: i
      real(8), intent(in) :: v

      select case (name)
      case ("emission_rate")
        q_set(i) = v
        q_on(i) = .true.
      case ("exit_temperature")
        ts_set(i) = v
        ts_on(i) = .true.
      case ("exit_velocity")
        vs_set(i) = v
        vs_on(i) = .true.
      end select

      end subroutine put

!!    --------------------------------------------------------------------
      subroutine echo (n)

      integer, intent(in) :: n
      real(8), dimension(:), allocatable :: val

      allocate (val(n))
      call reply ("@send")
      call get_bytes (val, 8_c_size_t * size(val, kind=c_size_t))
      call send_array (val)

      end subroutine echo

!!    --------------------------------------------------------------------
      subroutine send_array (val)

      real(8), dimension(:), intent(in) :: val
      real(8), dimension(:), allocatable :: buf

      call reply ("@bin " // itoa(size(val)))
      if (size(val) == 0) return
      buf = val
      if (axc_write (bin_out, buf, 8_c_size_t * size(buf, kind=c_size_t)) /= 0) error stop 3

      end subroutine send_array

!!    --------------------------------------------------------------------
      subroutine get_bytes (val, nbytes)

      real(8), dimension(:), intent(inout) :: val
      integer(c_size_t), intent(in) :: nbytes

      if (nbytes == 0) return
      if (axc_read (bin_in, val, nbytes) /= 0) error stop 3

      end subroutine get_bytes

!!    --------------------------------------------------------------------
      subroutine reply (line)

      character(len=*), intent(in) :: line

      if (axc_write_line (bin_out, line, len(line, kind=c_size_t)) /= 0) error stop 3

      end subroutine reply

!!    --------------------------------------------------------------------
      function itoa (i) result (s)

      integer, intent(in) :: i
      character(len=:), allocatable :: s
      character(len=24) :: buf

      write (buf, '(i0)') i
      s = trim(buf)

      end function itoa

      end module aermod_exchange
